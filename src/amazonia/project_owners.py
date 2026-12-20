"""Registration, scheduler admission and successor ownership for approved projects."""
from __future__ import annotations

import time
from dataclasses import asdict

from .execution import direct, scheduler_for
from .project_authorization import ACTIVE, TERMINAL, ProjectGrant
from .slurm import job_id, write_script
from .storage import Blocked, Store, digest, ident, read_json


def _config(store):
    from .remote_config import config_for
    return config_for(store)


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
