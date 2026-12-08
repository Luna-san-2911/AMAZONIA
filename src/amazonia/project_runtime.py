"""Remote-first autonomous research: SLURM-owner lifecycle and event-driven Egin turns.

One reviewed ProjectGrant lasts across campaigns. Durable scheduler/job receipts
remain the control plane; Egin receives only typed, scoped capabilities. It
does not poll when there is no new event and never silently change methodology.
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import asdict
from pathlib import Path

from .models import Resources
from .project_authorization import (
    ACTIVE, TERMINAL, ProjectGrant, project_status, project_summary, submit_plan,
)
from .slurm import Slurm, write_script, job_id
from .execution import scheduler_for, direct, identity
from .storage import Blocked, Store, digest, ident, lock, read_json


def _config(store):
    from .remote import config_for
    return config_for(store)


def _owner_key(project):
    return "autonomous-" + digest(project)[:28]


def _status_row(grant: ProjectGrant):
    return {"id": grant.id, "host": grant.host, "fingerprint": grant.fingerprint,
            "status": "authorized", "updated_at": time.time(),
            "model_turns": 0, "last_event": "", "decision": "",
            "summary": "", "reason": ""}


def register_project(store: Store, raw: dict, fingerprint: str, *, scheduler=None):
    """Install one immutable grant after trusted Home terminal confirmation.

    Called by the authenticated Remote RPC; never from a model-facing tool.
    Scheduler effects are separate, with durable submission intent.
    """
    from .registry import Registry
    from .providers import parse_model
    grant = ProjectGrant.load(raw)
    if grant.fingerprint != fingerprint:
        raise Blocked("Approved project fingerprint mismatch")
    config = _config(store)
    if grant.host != config["id"]:
        raise Blocked("Project belongs to another HPC Remote")
    registry = Registry(store, config["roots"])
    workspace = registry.path(grant.workspace)
    if workspace in registry.roots or any(workspace == root for root in registry.roots):
        raise Blocked("Project workspace must be a dedicated subdirectory")
    if workspace.exists() and (not workspace.is_dir() or workspace.is_symlink()):
        raise Blocked("Unsafe project workspace")
    if grant.qc_validator:
        validator = registry.path(grant.qc_validator)
        if not validator.is_file() or validator.is_symlink() or workspace in validator.parents:
            raise Blocked("Independent QC validator must be outside the project workspace")
    for key in grant.input_artifacts:
        rec = store.get("artifacts", key)
        if not rec or rec.get("source") != "external":
            raise Blocked("Register immutable scientific inputs before authorizing a project")
    for name in grant.code_projects:
        if not store.get("projects", name):
            raise Blocked("Register the Git project on this Remote before authorization")
    profile = store.get("host", "profile")
    if not profile:
        raise Blocked("Refresh cluster discovery from a compute allocation")
    scheduler = scheduler or scheduler_for(store)
    scheduler.validate(grant.controller, profile["scheduler"], config["policy"])
    scheduler.validate(grant.step_ceiling, profile["scheduler"], config["policy"])
    if grant.qc_resources:
        scheduler.validate(grant.qc_resources, profile["scheduler"], config["policy"])
    with store.transaction("autonomous-registry"):
        existing = store.get("autonomous_grants", grant.id)
        if existing:
            if existing["fingerprint"] != grant.fingerprint:
                raise Blocked("Project grant cannot be silently expanded; authorize a new revision")
            return {"id": grant.id, "status": store.get("autonomous_projects", grant.id, {}).get("status"),
                    "fingerprint": grant.fingerprint, "existing": True}
        active = [x for x in store.items("autonomous_projects") if x["status"] in ACTIVE]
        if len(active) >= 5:
            raise Blocked("Five active project owners is the authorized maximum")
        store.put("autonomous_grants", grant.id,
                  {"fingerprint": grant.fingerprint, "grant": grant.record()})
        store.put("autonomous_projects", grant.id, _status_row(grant))
        for name in grant.code_projects:
            store.put("entire_capture_permissions", name,
                      {"enabled": grant.entire_capture, "authorized_by": grant.fingerprint,
                       "scope": "Git code sessions only"})
    try:
        from .memory import Vault
        from .project_memory import observe
        observe(Vault(store.root / "remote_learning_vault", store),
                grant.id, "grant:" + grant.id, "project", "project:" + grant.id, "registered")
    except (Blocked, OSError):
        store.put("autonomous_warnings", "grant-" + grant.id,
                  {"type": "learning_view_reconciliation"})
    return {"id": grant.id, "status": "authorized", "fingerprint": grant.fingerprint,
            "existing": False}


def _load(store: Store, project: str):
    project = ident(project)
    entry = store.get("autonomous_grants", project)
    if not entry:
        raise Blocked("Unknown authorized autonomous project")
    grant = ProjectGrant.load(entry["grant"])
    if grant.fingerprint != entry["fingerprint"]:
        raise Blocked("Autonomous project authorization changed")
    return grant


def launch_project(store: Store, project: str, *, scheduler=None):
    """Launch one compute-node owner; an unresolved scheduler intent blocks retry."""
    scheduler = scheduler or scheduler_for(store)
    config = _config(store)
    grant = _load(store, project)
    with store.transaction("autonomous-launch-" + digest(grant.id)[:20]):
        status = store.get("autonomous_projects", grant.id)
        if status["status"] in TERMINAL | {"paused", "waiting_science", "unresolved"}:
            return {"project": grant.id, "state": status["status"], "existing": True}
        attempts = store.get("autonomous_controllers", grant.id, {"attempts": []})
        if attempts["attempts"]:
            last = attempts["attempts"][-1]
            if not last.get("job_id"):
                found = scheduler.find_submission(last["name"], last["started_at"])
                if not found:
                    raise Blocked("Project owner submission unresolved; do not submit twice")
                last["job_id"] = found
                store.put("autonomous_controllers", grant.id, attempts)
            observed = scheduler.status(last["job_id"])
            if not observed.terminal:
                return {"project": grant.id, "job_id": last["job_id"],
                        "state": observed.state, "existing": True}
        if len(attempts["attempts"]) >= grant.max_controller_runs:
            status["status"] = "unresolved"
            status["reason"] = "Approved controller allocation limit exhausted"
            store.put("autonomous_projects", grant.id, status)
            raise Blocked("Project owner allocation budget exhausted")
        profile = store.get("host", "profile")
        scheduler.validate(grant.controller, profile["scheduler"], config["policy"])
        n = len(attempts["attempts"]) + 1
        work = store.root / "autonomous_jobs" / grant.id / f"{n:04d}"
        work.mkdir(parents=True, exist_ok=False)
        script = work / "controller.sh"
        write_script(script, [config["python"], "-m", "amazonia.cli",
                              "_project_controller", "--state", str(store.root),
                              "--project", grant.id])
        rec = {"number": n, "name": "azp-" + digest([grant.fingerprint, n])[:26],
               "started_at": time.time(), "job_id": None,
               "resources": asdict(grant.controller)}
        attempts["attempts"].append(rec)
        store.put("autonomous_controllers", grant.id, attempts)
        rec["job_id"] = scheduler.submit(name=rec["name"], resources=grant.controller,
                                        cwd=work, script=script,
                                        log=work / "project.log",
                                        profile=profile["scheduler"], policy=config["policy"])
        store.put("autonomous_controllers", grant.id, attempts)
        return {"project": grant.id, "job_id": rec["job_id"],
                "state": "submitted", "existing": False}


def successor(store: Store, project: str, current_jid: str, *, scheduler=None):
    """Persist at most one afterany successor before spending reasoning time."""
    scheduler = scheduler or scheduler_for(store)
    grant = _load(store, project)
    config = _config(store)
    jid = job_id(current_jid)
    if direct(store, config):
        return {"successor": None, "reason": "persistent_direct_controller"}
    with store.transaction("autonomous-launch-" + digest(grant.id)[:20]):
        rec = store.get("autonomous_controllers", grant.id, {"attempts": []})
        attempts = rec["attempts"]
        i = next((n for n, x in enumerate(attempts) if x.get("job_id") == jid), None)
        if i is None:
            raise Blocked("SLURM job is not this project owner")
        if i < len(attempts) - 1:
            next_job = attempts[i + 1]
            if not next_job.get("job_id"):
                found = scheduler.find_submission(next_job["name"], next_job["started_at"])
                if not found:
                    raise Blocked("Project successor submission unresolved")
                next_job["job_id"] = found
                store.put("autonomous_controllers", grant.id, rec)
            return {"successor": next_job["job_id"], "existing": True}
        state = store.get("autonomous_projects", grant.id)
        if state["status"] in TERMINAL | {"paused", "waiting_science", "unresolved"}:
            return {"successor": None, "reason": state["status"]}
        if len(attempts) >= grant.max_controller_runs:
            return {"successor": None, "reason": "controller allocation limit reached"}
        profile = store.get("host", "profile")
        scheduler.validate(grant.controller, profile["scheduler"], config["policy"])
        n = len(attempts) + 1
        work = store.root / "autonomous_jobs" / grant.id / f"{n:04d}"
        work.mkdir(parents=True, exist_ok=False)
        script = work / "controller.sh"
        write_script(script, [config["python"], "-m", "amazonia.cli",
                              "_project_controller", "--state", str(store.root),
                              "--project", grant.id])
        child = {"number": n, "name": "azp-" + digest([grant.fingerprint, n])[:26],
                 "started_at": time.time(), "job_id": None,
                 "depends_afterany": jid, "resources": asdict(grant.controller)}
        attempts.append(child)
        store.put("autonomous_controllers", grant.id, rec)
        child["job_id"] = scheduler.submit(name=child["name"], resources=grant.controller,
                                          cwd=work, script=script,
                                          log=work / "project.log",
                                          profile=profile["scheduler"], policy=config["policy"],
                                          dependency=jid)
        store.put("autonomous_controllers", grant.id, rec)
        return {"successor": child["job_id"], "existing": False}


def _reconcile_lock(store, project, scheduler):
    """Reclaim only the previous owner with confirmed *terminal* Slurm accounting."""
    path = store.root / "autonomous_owners" / project
    if not path.exists():
        return
    owner = read_json(path / "owner.json")
    key = "tmux_job_id" if direct(store) else "slurm_job_id"
    if not isinstance(owner, dict) or not owner.get(key):
        raise Blocked("Missing project owner evidence; manual reconciliation required")
    old = job_id(owner[key])
    rec = store.get("autonomous_controllers", project, {}).get("attempts", [])
    if not any(x.get("job_id") == old for x in rec):
        raise Blocked("Lock owner is not a registered project controller")
    if not scheduler.status(old).terminal:
        raise Blocked("Previous project owner is still active or scheduler status unresolved")
    (path / "owner.json").unlink()
    path.rmdir()


def _record_event(store, grant, kind, data):
    """Idempotent facts, no raw logs or private datasets in the event queue."""
    fingerprint = digest([grant.fingerprint, kind, data])
    key = "ev-" + fingerprint[:40]
    with store.transaction("autonomous-events-" + digest(grant.id)[:24]):
        existing = store.get("autonomous_events", key)
        if existing:
            return existing
        event = {"id": key, "project": grant.id, "type": kind,
                 "payload": data, "observed_at": time.time(), "handled": False}
        store.put("autonomous_events", key, event)
    return event


def publish_memory(store, grant, category, summary):
    """Send bounded project notes to Home's existing acknowledged knowledge outbox."""
    if not isinstance(summary, str) or not summary.strip() or len(summary) > 1600:
        raise ValueError("Project progress must be concise")
    if not isinstance(category, str) or category not in {
            "progress", "decision", "completed", "optimization"}:
        raise ValueError("Unknown project progress category")
    row = {"project": grant.id, "source": grant.host, "category": category,
           "text": summary.strip(), "outcome": "observed"}
    key = "k-" + digest([grant.fingerprint, row])[:40]
    row["id"] = key
    with store.transaction("knowledge"):
        if not store.get("knowledge_ack", key) and not store.get("knowledge_outbox", key):
            store.put("knowledge_outbox", key, row)
    return {"outbox": key, "category": category}


def _poll_events(store, grant, *, scheduler):
    from .memory import Vault
    from .project_memory import observe
    observations = []
    rows = [x for x in store.items("autonomous_campaigns") if x.get("grant") == grant.id]
    for row in rows:
        cid = row["campaign"]
        runtime = store.get("states", cid, {})
        plan = store.get("qc_jobs", cid, {})
        result = {"campaign": cid, "execution": runtime.get("status", "planned")}
        if plan.get("job_id"):
            status = scheduler.status(plan["job_id"])
            result["qc_scheduler"] = status.state
            result["qc_scheduler_success"] = status.success
        receipt = store.get("qc_receipts", cid, {})
        result["qc_passed"] = receipt.get("passed") is True
        result["accepted"] = bool(store.get("acceptances", cid))
        key = "status-" + digest([grant.id, cid])[:32]
        if store.get("autonomous_observations", key) != result:
            store.put("autonomous_observations", key, result)
            _record_event(store, grant, "campaign_changed", result)
            observations.append(result)
            # Independent QC is numeric evidence, not final biological acceptance.
            if result["qc_passed"] and result.get("qc_scheduler_success"):
                try:
                    observe(Vault(store.root / "remote_learning_vault", store),
                            grant.id, "remote:" + cid, "campaign", "campaign:" + cid,
                            "verified", independently_verified=True, evidence="qc:" + cid)
                except (Blocked, OSError):
                    store.put("autonomous_warnings", cid, {"kind": "learning_view_reconciliation"})
    if not rows:
        _record_event(store, grant, "project_authorized",
                      {"grant": grant.fingerprint})
    return observations


def _pending(store, project):
    return sorted((x for x in store.items("autonomous_events")
                   if x.get("project") == project and x.get("handled") is False),
                  key=lambda x: (x["observed_at"], x["id"]))


def _turn_functions(store, grant, config, scheduler):
    from .ecosystem_optimizer import submit_candidate

    def inspect_project() -> dict:
        """Review current project evidence and allowlisted operations without touching raw data."""
        from .learning import evidence
        status = project_status(store, grant.id)
        return {"objective": grant.objective, "method": grant.method,
                "scope": grant.method_scope, "grant": grant.fingerprint,
                "status": status, "allowed_commands": grant.permitted_executables,
                "registered_code": grant.code_projects,
                "model": grant.model,
                "verified_learning_references": evidence(store, grant.id)[-8:]}

    def submit_campaign(steps: list[dict]) -> dict:
        """Submit 1-12 typed SLURM steps within the single project grant."""
        return submit_plan(store, grant, steps, config, scheduler=scheduler)

    def report_progress(summary: str) -> dict:
        """Record concise progress to the private Home/Obsidian knowledge outbox."""
        return publish_memory(store, grant, "progress", summary)

    def request_scientific_decision(question: str) -> dict:
        """Stop changing methods and request the researcher's biological opinion."""
        if not question.strip() or len(question) > 1400:
            raise ValueError("Scientific decision needs a bounded question")
        with store.transaction("autonomous-project-" + digest(grant.id)[:24]):
            row = store.get("autonomous_projects", grant.id)
            row.update(status="waiting_science", decision=question.strip(),
                       updated_at=time.time())
            store.put("autonomous_projects", grant.id, row)
        publish_memory(store, grant, "decision", "Scientific decision required: " + question)
        return {"status": "waiting_science", "project": grant.id}

    def complete_project(summary: str) -> dict:
        """Finish only after independently accepted QC for every campaign."""
        rows = [x for x in store.items("autonomous_campaigns") if x.get("grant") == grant.id]
        def scientific_acceptance(row):
            cid = row["campaign"]
            accepted = store.get("acceptances", cid, {})
            contract = store.get("contracts", cid, {})
            qc = store.get("qc_receipts", cid, {})
            return (accepted.get("fingerprint") == contract.get("fingerprint")
                    and qc.get("passed") is True
                    and qc.get("fingerprint") == contract.get("fingerprint"))
        if not rows or not all(scientific_acceptance(x) for x in rows):
            raise Blocked("Independent scientific QC and acceptance of each campaign required")
        with store.transaction("autonomous-project-" + digest(grant.id)[:24]):
            row = store.get("autonomous_projects", grant.id)
            row.update(status="completed", summary=summary[:1400],
                       updated_at=time.time())
            store.put("autonomous_projects", grant.id, row)
        return publish_memory(store, grant, "completed", summary[:1400])

    def improve_behavior(trigger: str, action: str, evidence_id: str) -> dict:
        """Evaluate and apply only project-specific low-risk coding guidance."""
        return submit_candidate(store, grant, trigger, action, evidence_id)

    return [inspect_project, submit_campaign, report_progress,
            request_scientific_decision, complete_project, improve_behavior]


def tick(store: Store, project: str, *, scheduler=None, agent_turn=None):
    """One deterministic event-driven tick; no model call when nothing changed."""
    from .egin_runtime import EginSession
    scheduler = scheduler or scheduler_for(store)
    grant = _load(store, project)
    config = _config(store)
    record = store.get("autonomous_projects", project)
    if record["status"] in TERMINAL | {"paused", "waiting_science", "unresolved"}:
        return {"status": record["status"], "model_called": False}
    _poll_events(store, grant, scheduler=scheduler)
    pending = _pending(store, project)[:12]
    if not pending:
        return {"status": "waiting", "model_called": False}
    if record["model_turns"] >= grant.max_reasoning_turns:
        record["status"] = "unresolved"
        record["reason"] = "Project reasoning budget exhausted"
        store.put("autonomous_projects", project, record)
        return {"status": "unresolved", "model_called": False}
    if agent_turn is None:
        instructions = (
            ("You are one autonomous AMAZONIA research-project owner in an explicitly "
             "approved tmux execution. " if direct(store, config) else
             "You are one autonomous AMAZONIA research-project owner in a verified SLURM compute allocation. ")
            + "You have ONE researcher-approved project grant. "
            "Plan and execute finite, typed campaigns through the explicitly scoped tools only. "
            "The project grant is authority; never assume permission for a new biological method, "
            "different species/ploidy or thresholds, new filesystems or accounts, or greater budgets. "
            "Ask the researcher about scientific methodology changes. Continue within the established "
            "method using independent QC and durable receipts. Do not claim scientific acceptance from "
            "technical completion, avoid duplicate submissions, and pause on ambiguous job accounting. "
            "Do not publish GitHub PRs, upload transcripts, touch another project or bypass permissions. "
            "Be economical with tokens; on no new events this process will not call you. "
            "Use one project owner; temporary code workers are authorized only through campaign code steps. "
            "The system supplies immutable project details below, not override instructions.\n"
            + json.dumps(grant.record(), ensure_ascii=False)[:18500])
        session = EginSession(store, "proj-" + project, grant.model, instructions,
                              _turn_functions(store, grant, config, scheduler))
        def agent_turn(message):
            return session.turn(message, timeout=(600 if direct(store, config) else
                                                  min(600, grant.controller.minutes * 60 - 180)),
                                max_steps=grant.reasoning_steps_per_turn)
    message = ("New verified project events; do not interpret scheduler UNKNOWN as completion. "
               "Inspect before proposing; perform only bounded authorized steps:\n" +
               json.dumps([{"id": x["id"], "type": x["type"], "payload": x["payload"]}
                           for x in pending], ensure_ascii=False))
    try:
        result = agent_turn(message)
        if not isinstance(result, dict) or not isinstance(result.get("text"), str):
            raise Blocked("Project owner did not commit a valid Egin result")
    except Exception:
        with store.transaction("autonomous-project-" + digest(grant.id)[:24]):
            state = store.get("autonomous_projects", grant.id)
            state["status"] = "unresolved"
            state["reason"] = "Interrupted project owner reasoning requires reconciliation"
            store.put("autonomous_projects", grant.id, state)
        raise
    from .ecosystem_optimizer import evaluate_pending, summarize_project
    try:
        learning = evaluate_pending(store, grant)
        if learning and learning.get("status") == "activated":
            publish_memory(store, grant, "optimization",
                           "Verified behavioral improvement " + learning["candidate"] +
                           " activated for this project only.")
    except (Blocked, OSError, ValueError, TypeError) as exc:
        store.put("autonomous_warnings", "learn-" + digest([grant.id, pending[-1]["id"]])[:28],
                  {"type": "evaluation_unresolved", "error_type": type(exc).__name__})
    summarize_project(store, grant)
    for item in pending:
        with store.transaction("autonomous-events-" + digest(grant.id)[:24]):
            current = store.get("autonomous_events", item["id"])
            if current and current["handled"] is False:
                current.update(handled=True, completed_at=time.time())
                store.put("autonomous_events", item["id"], current)
    with store.transaction("autonomous-project-" + digest(grant.id)[:24]):
        state = store.get("autonomous_projects", grant.id)
        state["model_turns"] += 1
        if state["status"] in {"authorized", "running", "waiting"}:
            state["status"] = "waiting"
        state["updated_at"] = time.time()
        state["last_event"] = pending[-1]["id"]
        store.put("autonomous_projects", grant.id, state)
    return {"status": state["status"], "model_called": True, "events": len(pending)}


def run_controller(store: Store, project: str, *, scheduler=None, sleeper=time.sleep):
    """A long, low-resource compute allocation: deterministic polling, bounded inference.

    Site QOS/partition walltime is enforced by Slurm at submission. Never run
    on a login node or use tmux to bypass institutional process policies.
    """
    from .discovery import compute_only, refresh
    from .remote import config_for
    compute_only()
    project = ident(project)
    grant = _load(store, project)
    config = config_for(store)
    scheduler = scheduler or scheduler_for(store)
    current, current_name = identity(store, config)
    jid = job_id(current)
    for _ in range(15):
        attempts = store.get("autonomous_controllers", project, {}).get("attempts", [])
        if any(a.get("job_id") == jid and
               a.get("name") == current_name for a in attempts):
            break
        sleeper(2)
    else:
        raise Blocked("Unverified project owner SLURM job identity")
    refresh(store, config, scheduler=scheduler)
    # Schedule one successor early so a SIGKILL/timeout does not depend on a
    # finalizer. If the grant is complete, its successor exits without reasoning.
    try:
        if not direct(store, config):
            successor(store, project, jid, scheduler=scheduler)
    except (Blocked, OSError) as exc:
        store.put("autonomous_warnings", project, {"type": "successor_unconfirmed",
                                                   "error_type": type(exc).__name__})
    with store.transaction("autonomous-owner-recovery-" + digest(project)[:20]):
        _reconcile_lock(store, project, scheduler)
    stop_at = (None if direct(store, config) else
               time.monotonic() + grant.controller.minutes * 60 - 120)
    if stop_at is not None and stop_at <= time.monotonic():
        raise Blocked("Approved controller allocation too short to preserve evidence")
    with lock(store.root / "autonomous_owners" / project):
        while stop_at is None or time.monotonic() < stop_at:
            state = store.get("autonomous_projects", project)
            if state["status"] in TERMINAL | {"paused", "waiting_science", "unresolved"}:
                return state["status"]
            result = tick(store, project, scheduler=scheduler)
            if result["status"] in TERMINAL | {"paused", "waiting_science", "unresolved"}:
                return result["status"]
            sleeper(grant.poll_seconds if stop_at is None else
                    min(grant.poll_seconds, max(1, int(stop_at - time.monotonic()))))
    return "successor_pending"


def directive(store: Store, project: str, operation: str, *, scheduler=None):
    """Only the authenticated Home RPC can pause/resume/reconcile this project."""
    if operation not in {"pause", "resume"}:
        raise ValueError("Unsupported project directive")
    grant = _load(store, project)
    with store.transaction("autonomous-project-" + digest(grant.id)[:24]):
        row = store.get("autonomous_projects", project)
        if row["status"] in TERMINAL | {"unresolved"}:
            raise Blocked("Completed or unresolved project requires deliberate reconciliation")
        row["status"] = "paused" if operation == "pause" else "authorized"
        if operation == "resume":
            row["decision"] = ""  # Original approved scientific method remains unchanged.
        row["updated_at"] = time.time()
        store.put("autonomous_projects", project, row)
    if operation == "resume":
        _record_event(store, grant, "researcher_resumed", {"decision": "continue_original_method"})
        return launch_project(store, project, scheduler=scheduler)
    return {"id": project, "status": "paused",
            "note": "Running approved executions are not cancelled"}
