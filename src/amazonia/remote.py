"""Remote-side campaign RPC, controller recovery and worker verification.

SSH transport and Home-side bootstrap are in remote_transport. This module
remains the versioned Remote RPC facade; all scheduler effects require
persisted, approved contracts and explicit accounting evidence.
"""
from __future__ import annotations

import re
import time
from dataclasses import asdict
from pathlib import Path

from . import PROTOCOL
from .campaign_owners import launch, ensure_successor, reconcile_owner
from .remote_config import config_for
from .campaign import controller
from .campaign_contracts import approve, load_contract
from .discovery import compute_only, refresh
from .memory import acknowledge
from .models import Campaign, Resources
from .slurm import Slurm
from .execution import scheduler_for, direct, identity
from .storage import Blocked, Store, digest, ident
from .remote_transport import Host, Remote, absolute_posix, ssh


def configure(store: Store, config: dict):
    compute_only()
    ident(config["id"])
    for root in config["roots"]:
        absolute_posix(root)
        if not Path(root).is_dir():
            raise Blocked("Authorized project root does not exist")
    with store.transaction("configuration"):
        if config.get("headquarters_id"):
            ident(config["headquarters_id"])
        if not re.fullmatch(r"[0-9a-f]{40}", config.get("revision", "")):
            raise Blocked("Remote Git revision must be pinned at installation")
        expected_python = absolute_posix(config["python"])
        if "/revisions/" + config["revision"] + "/.venv/" not in expected_python:
            raise Blocked("Configured executable must belong to the pinned installation revision")
        schema = store.get("host", "state_schema")
        if schema and schema.get("version") != 1:
            raise Blocked("Unknown remote storage schema; migration required")
        if schema is None and store.get("host", "config"):
            raise Blocked("Existing pre-schema remote installation requires explicit migration")
        old = store.get("host", "config")
        if old and old != config:
            raise Blocked("Changing an existing host requires explicit migration")
        store.put("host", "config", config)
        if schema is None:
            store.put("host", "state_schema", {"version": 1,
                                              "installed_revision": config["revision"]})
    return {"configured": config["id"], "revision": config["revision"], "state_schema": 1}


def summary(store: Store, *, scheduler: Slurm | None = None):
    scheduler = scheduler or scheduler_for(store)
    config = config_for(store)
    states = store.items("states")
    by_id = {x["id"]: x for x in states}
    result = []
    for contract in store.items("contracts"):
        c = Campaign.load(contract["contract"])
        state = by_id.get(c.id, {"status": "planned", "steps": {}})
        controllers = store.get("controllers", c.id, {}).get("attempts", [])
        latest = controllers[-1] if controllers else None
        controller_status = None
        if latest and latest.get("job_id"):
            controller_status = asdict(scheduler.status(latest["job_id"]))
        acceptance = store.get("acceptances", c.id)
        quality = store.get("qc_receipts", c.id)
        quality_job = store.get("qc_jobs", c.id)
        warning = store.get("qc_warnings", c.id)
        quality_state = (scheduler.status(quality_job["job_id"])
                         if quality_job and quality_job.get("job_id")
                         and not acceptance else None)
        if acceptance:
            science_status = "scientifically_accepted"
        elif quality is not None and quality.get("passed") is True:
            science_status = ("qc_passed_awaiting_review" if quality_state
                              and quality_state.success else "qc_receipt_unconfirmed")
        elif quality is not None:
            science_status = "qc_failed"
        elif quality_job is not None:
            if quality_state and quality_state.terminal:
                science_status = ("qc_missing_receipt_after_success"
                                  if quality_state.success else "qc_job_failed")
            elif quality_state and quality_state.state == "UNKNOWN":
                science_status = "qc_job_accounting_unresolved"
            else:
                science_status = "qc_submitted_or_running"
        elif warning:
            science_status = "qc_submission_requires_reconciliation"
        elif state["status"] == "technical_complete":
            science_status = "qc_not_completed"
        else:
            science_status = "not_yet_technically_complete"
        result.append({"id": c.id, "project": c.project, "status": state["status"],
                       "scientific_status": science_status, "qc_warning": warning,
                       "updated_at": state.get("updated_at"), "reason": state.get("reason"),
                       "controller": latest, "controller_status": controller_status,
                       "job_count": sum(len(s["attempts"]) for s in state["steps"].values()),
                       "active_steps": sum(s["status"] in {"active", "preflight_active"} for s in state["steps"].values())})
    return {"host": config["id"], "observed_at": time.time(), "campaigns": result,
            "profile_observed_at": store.get("host", "profile", {}).get("observed_at")}


def _accept_campaign(store, p, config, scheduler):
    cid = ident(p["id"])
    c = load_contract(store, cid)
    if c.fingerprint != p["fingerprint"]:
        raise Blocked("Scientific acceptance contract mismatch")
    evidence = p["evidence"]
    if not isinstance(evidence, str) or not evidence.strip() or len(evidence) > 40000:
        raise ValueError("Explicit scientific review evidence required")
    from .registry import Registry
    registry = Registry(store, config["roots"])
    with store.transaction("acceptances"):
        state = store.get("states", cid)
        if not state or state["status"] != "technical_complete":
            raise Blocked("Campaign has not technically completed")
        # No large-file access or scientific assessment on the login node.
        # These expensive checks execute only in a registered QC allocation.
        receipt = store.get("qc_receipts", cid)
        plan = store.get("qc_plans", cid)
        qc_job = store.get("qc_jobs", cid)
        if not receipt or not plan or not qc_job or not receipt.get("passed"):
            raise Blocked("Approved independent scientific QC must pass before acceptance")
        quality_state = scheduler.status(qc_job["job_id"])
        if not quality_state.success:
            raise Blocked("QC scheduler job must be confirmed COMPLETED with exit code 0 before acceptance")
        from .scientific_qc import QCPlan
        approved_qc = QCPlan.load(plan)
        expected_metrics = {item.metric: item for item in approved_qc.criteria}
        observed_metrics = receipt.get("metrics", {})
        if (receipt["fingerprint"] != c.fingerprint
                or approved_qc.fingerprint != c.fingerprint
                or receipt["plan_sha256"] != digest(plan)
                or receipt["job_id"] != qc_job.get("job_id")
                or not expected_metrics
                or set(observed_metrics) != set(expected_metrics)):
            raise Blocked("Scientific QC receipt is unverified or inconsistent")
        for name, approved in expected_metrics.items():
            observed = observed_metrics[name]
            value = observed.get("value")
            if (type(value) not in (int, float)
                or not __import__("math").isfinite(value)
                or observed.get("operator") != approved.operator
                or observed.get("threshold") != approved.threshold
                or observed.get("passed") is not True):
                raise Blocked("Scientific QC thresholds or measured evidence have changed")
            condition = (value >= approved.threshold if approved.operator == "min" else
                         value <= approved.threshold if approved.operator == "max" else
                         value == approved.threshold)
            if not condition:
                raise Blocked("Scientific QC evidence does not meet the approved threshold")
        expected = {art["id"]: art["sha256"] for art in state["artifacts"]}
        if not expected or receipt["artifacts"] != expected:
            raise Blocked("QC was not performed on these exact campaign outputs")
        if any(not store.get("artifacts", key)
               or store.get("artifacts", key)["sha256"] != value
               for key, value in expected.items()):
            raise Blocked("Published artifact registry has changed since QC")
        artifacts = sorted(expected)
        old = store.get("acceptances", cid)
        record = {"campaign": cid, "fingerprint": c.fingerprint,
                  "evidence": evidence, "artifacts": sorted(artifacts),
                  "qc_receipt_sha256": digest(receipt)}
        if old:
            if {k: old[k] for k in record} != record:
                raise Blocked("Acceptance already recorded; preserve original")
            return old
        record["accepted_at"] = time.time()
        store.put("acceptances", cid, record)
    return record


def dispatch(store: Store, request: dict, *, scheduler: Slurm | None = None):
    if request.get("protocol") != PROTOCOL:
        raise Blocked("Unsupported protocol")
    op = request["operation"]
    p = request.get("payload", {})
    config = config_for(store)
    scheduler = scheduler or scheduler_for(store, config)
    if op == "status":
        status = summary(store, scheduler=scheduler)
        from .project_authorization import project_summary
        status["autonomous_projects"] = project_summary(store)
        from .remote_egin import node_status
        status["egin"] = node_status(store)
        return status
    if op == "project_start":
        from .project_runtime import register_project, launch_project
        registered = register_project(store, p["grant"], p["fingerprint"], scheduler=scheduler)
        launched = launch_project(store, registered["id"], scheduler=scheduler)
        return {"registration": registered, "controller": launched}
    if op == "project_status":
        from .project_authorization import project_status
        return project_status(store, p["project"])
    if op == "project_directive":
        from .project_runtime import directive
        return directive(store, p["project"], p["directive"], scheduler=scheduler,
                         **{k: p[k] for k in ("question", "answer") if k in p})
    if op == "profile":
        profile = store.get("host", "profile")
        if profile is not None:
            from .egin_runtime import EGIN_REVISION
            receipt = store.get("runtime", "egin", {})
            profile = {**profile, "egin": {
                "registered": receipt.get("revision") == EGIN_REVISION,
                "note": "Binary digest and provider credentials are verified in the compute allocation."}}
        return profile
    if op == "software_inventory":
        from .software import inventory
        return inventory(store)
    if op == "register_input":
        from .inputs import register_request
        req = Resources(**p["resources"])
        return register_request(store, key=p["key"], path=p["path"],
                                expected_sha256=p.get("expected_sha256"),
                                resources=req, config=config, scheduler=scheduler)
    if op == "input_status":
        key = ident(p["key"])
        request = store.get("input_jobs", key)
        if not request:
            raise Blocked("No input registration request")
        # Source data need not be read by the login-node RPC.
        status = None
        if request.get("job_id"):
            status = asdict(scheduler.status(request["job_id"]))
        return {"id": key, "status": request["status"], "scheduler": status,
                "sha256": request.get("artifact", {}).get("sha256"),
                "size": request.get("artifact", {}).get("size")}
    if op == "register_project":
        from .code import register_project
        from .registry import Registry
        path = Registry(store, config["roots"]).path(p["directory"])
        if path not in [Path(x).resolve(strict=True) for x in config["roots"]]:
            # A registered source must be inside, not above, an approved root.
            return register_project(store, ident(p["project"]), str(path))
        raise Blocked("Refuse to register the entire authorized storage root as a project")
    if op == "campaign":
        cid = ident(p["id"])
        from .outcomes import campaign_record
        return {"contract": store.get("contracts", cid), "verification": campaign_record(store, cid),
                "state": store.get("states", cid),
                "controllers": store.get("controllers", cid)}
    if op == "submit":
        c = Campaign.load(p["contract"])
        if c.host != config["id"] or c.fingerprint != p["fingerprint"]:
            raise Blocked("Campaign host or approved fingerprint mismatch")
        # Store approved contracts here; the compute-node controller performs
        # path and scientific-input checks before any scientific job runs.
        approve(store, c, config["roots"])
        if p.get("qc_plan") is not None:
            from .scientific_qc import register_qc_contract
            register_qc_contract(store, config, p["qc_plan"])
        launched = launch(store, c.id, scheduler=scheduler)
        successor = ({"successor": None, "reason": "persistent_direct_controller"}
                     if direct(store, config)
                     else ensure_successor(store, c.id, launched["job_id"], scheduler=scheduler))
        return {**launched, **successor}
    if op == "supervise_campaign":
        cid = ident(p["id"])
        if not isinstance(p.get("fingerprint"), str):
            raise Blocked("Missing approved campaign fingerprint")
        return launch(store, cid, scheduler=scheduler, recovery=p["fingerprint"])
    if op == "resume":
        cid = ident(p["id"])
        scheduler = scheduler or scheduler_for(store)
        c = load_contract(store, cid)
        current = store.get("controllers", cid, {"attempts": []})["attempts"]
        if current:
            last = current[-1]
            if not last.get("job_id") or not scheduler.status(last["job_id"]).terminal:
                raise Blocked("Existing controller must be confirmed terminal before manual resume")
        reconcile_owner(store, cid, scheduler=scheduler)
        with store.transaction("directives"):
            state = store.get("states", cid)
            if state and state["status"] == "blocked":
                state["status"] = "planned"
                store.put("states", cid, state)
            store.put("directives", cid, {"pause": False})
        launched = launch(store, cid, scheduler=scheduler)
        successor = ({"successor": None, "reason": "persistent_direct_controller"}
                     if direct(store, config)
                     else ensure_successor(store, cid, launched["job_id"], scheduler=scheduler))
        return {**launched, **successor}
    if op == "pause":
        cid = ident(p["id"])
        load_contract(store, cid)
        with store.transaction("directives"):
            store.put("directives", cid, {"pause": True})
        return {"id": cid, "pause_requested": True}
    if op == "submit_qc":
        from .scientific_qc import plan_qc
        return plan_qc(store, config, p["plan"], scheduler=scheduler)
    if op == "qc_status":
        cid = ident(p["id"])
        job = store.get("qc_jobs", cid)
        state = asdict(scheduler.status(job["job_id"])) if job and job.get("job_id") else None
        return {"campaign": cid, "job": job, "receipt": store.get("qc_receipts", cid),
                "scheduler_status": state}
    if op == "accept":
        return _accept_campaign(store, p, config, scheduler)
    if op == "knowledge":
        # Scope and size are enforced by the Remote, not only by the Home
        # caller. Importing a batch never grants access to other projects.
        projects = p.get("projects")
        if (not isinstance(projects, list) or not 1 <= len(projects) <= 128
                or any(not isinstance(x, str) for x in projects)):
            raise Blocked("Remote memory request requires explicit project scope")
        allowed = {ident(x) for x in projects}
        limit = p.get("limit", 24)
        if type(limit) is not int or not 1 <= limit <= 24:
            raise Blocked("Remote memory batch exceeds limit")
        rows = []
        for update in store.items("knowledge_outbox"):
            if update["project"] in allowed:
                if len(update.get("text", "").encode("utf-8")) > 8_000:
                    raise Blocked("Oversized remote observation needs manual reconciliation")
                rows.append(update)
                if len(rows) >= limit:
                    break
        return rows
    if op == "ack":
        acknowledge(store, p["receipt"])
        return {"acknowledged": p["receipt"]["id"]}
    raise Blocked("Unknown remote operation")


def run_controller(store: Store, cid: str):
    compute_only()
    config = config_for(store)
    # A current profile is needed because an installation can outlive changes
    # to a cluster. Probe on compute, not on the login node.
    refresh(store, config)
    scheduler = scheduler_for(store, config)
    current, current_name = identity(store, config)
    if not current:
        raise Blocked("Controller must have a registered execution ID")
    for _ in range(15):
        registered = store.get("controllers", cid, {"attempts": []})["attempts"]
        if any(a.get("job_id") == current and
               a.get("name") == current_name for a in registered):
            break
        time.sleep(2)
    else:
        raise Blocked("Controller scheduler receipt not persisted or job identity mismatched")
    try:
        successor = ({"successor": None, "reason": "persistent_direct_controller"}
                     if direct(store, config)
                     else ensure_successor(store, cid, current, scheduler=scheduler))
    except (Blocked, OSError) as exc:
        successor = {"successor": None, "error": str(exc), "recovery": "not_guaranteed"}
        store.put("recovery_warnings", cid, successor)
    reconcile_owner(store, cid, scheduler=scheduler)
    result = controller(store, cid, config)
    c = load_contract(store, cid)
    state = store.get("states", cid)
    if result == "technical_complete":
        qc_plan = store.get("qc_plans", cid)
        if qc_plan:
            from .scientific_qc import plan_qc
            try:
                plan_qc(store, config, qc_plan, scheduler=scheduler)
            except (Blocked, OSError) as exc:
                # Preserve the finite campaign; scientific acceptance remains
                # blocked until the independent QC submission is reconciled.
                store.put("qc_warnings", cid, {"reason": str(exc),
                                               "needs_reconciliation": True})
    if state and result in {"technical_complete", "failed", "blocked"}:
        # Export a scoped operational observation; not a scientific verdict.
        update_id = "k-" + digest([c.fingerprint, state])[:40]
        # Only bounded identifiers and technical status travel to Home:
        # never raw logs, biomedical payloads, or freeform failure reasons.
        artifacts = state.get("artifacts", [])
        artifact_ids = [str(a.get("id", ""))[:96] for a in artifacts[:12]
                        if isinstance(a, dict)]
        update = {"id": update_id, "project": c.project, "source": c.host,
                  "campaign": cid,
                  "outcome": "completed" if result == "technical_complete"
                             else "failed" if result == "failed" else "observed",
                  "text": f"Campaign {cid}: {result}.\n"
                          f"Registered artifact IDs: {', '.join(artifact_ids)[:1200]}.\n"
                          "Technical completion does not establish scientific validity."}
        with store.transaction("knowledge"):
            if not store.get("knowledge_ack", update_id):
                store.put("knowledge_outbox", update_id, update)
    return result



def run_agent_step(store: Store, campaign_id: str, step_id: str) -> dict:
    """Preserve the versioned CLI/Remote API while isolating Egin execution."""
    from .remote_agent_worker import run_agent_step as execute_agent_step
    return execute_agent_step(store, campaign_id, step_id)
