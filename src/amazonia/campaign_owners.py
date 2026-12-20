"""Scheduler admission, successor accounting and recovery of controller ownership."""
from __future__ import annotations

import time
from dataclasses import asdict

from .campaign import Runner, load_contract
from .execution import direct, scheduler_for
from .remote_config import config_for
from .slurm import Slurm, job_id, write_script
from .storage import Blocked, Store, digest, ident, read_json


def launch(store: Store, campaign_id: str, *, scheduler: Slurm | None = None, recovery=None):
    """Record one controller intent, reconcile it after ambiguous responses.

    Subsequent controllers can resume only after a confirmed terminal owner.
    No automatic deletion of stale controller locks or scheduler retries.
    """
    scheduler = scheduler or scheduler_for(store)
    config = config_for(store)
    c = load_contract(store, campaign_id)
    if c.host != config["id"]:
        raise Blocked("Campaign assigned to a different host")
    with store.transaction("launch-" + digest(c.id)[:24]):
        rec = store.get("controllers", c.id, {"attempts": []})
        if recovery is not None:
            if c.fingerprint != recovery or not rec["attempts"]:
                raise Blocked("Recovery needs an existing matching controller intent")
            state = store.get("states", c.id, {}).get("status", "planned")
            if store.get("directives", c.id, {}).get("pause") or state in {
                    "blocked", "failed", "cancelled", "technical_complete", "paused"}:
                return {"state": state, "stop": True}
        if rec["attempts"]:
            old = rec["attempts"][-1]
            if not old.get("job_id"):
                jid = scheduler.find_submission(old["name"], old["started_at"])
                if not jid:
                    raise Blocked("Previous controller submission is unresolved")
                old["job_id"] = jid
                store.put("controllers", c.id, rec)
            status = scheduler.status(old["job_id"])
            if not status.terminal:
                return {"job_id": old["job_id"], "state": status.state, "existing": True}
            if recovery is not None:
                if status.state not in {"FAILED", "TIMEOUT", "NODE_FAIL", "PREEMPTED", "OUT_OF_MEMORY"}:
                    return {"state": status.state, "stop": True}
                if sum(bool(a.get("automatic_recovery")) for a in rec["attempts"]) >= 2:
                    raise Blocked("Automatic controller recovery limit reached")
            if (store.root / "owners" / c.id).exists():
                reconcile_owner(store, c.id, scheduler=scheduler)
            if store.get("states", c.id, {}).get("status") in {"technical_complete", "failed", "cancelled"}:
                return {"job_id": old["job_id"], "state": "finished", "existing": True}
        profile = store.get("host", "profile")
        if not profile:
            raise Blocked("Run cluster discovery first")
        resources = c.controller
        scheduler.validate(resources, profile["scheduler"], config["policy"])
        # Conservatively account for every requested controller allocation.
        spent_cpu, spent_gpu = Runner(store, c, config, scheduler).spend()
        qc_cpu, qc_gpu = Runner(store, c, config, scheduler).qc_reserved()
        if (spent_cpu + resources.cpus*resources.minutes + qc_cpu > c.max_cpu_minutes or
                spent_gpu + resources.gpus*resources.minutes + qc_gpu > c.max_gpu_minutes):
            raise Blocked("Insufficient approved budget for controller allocation")
        n = len(rec["attempts"]) + 1
        work = store.root / "controller_scripts" / c.id / f"{n:04d}"
        work.mkdir(parents=True, exist_ok=False)
        script = work / "controller.sh"
        write_script(script, [config["python"], "-m", "amazonia.cli",
                              "_controller", "--state", str(store.root),
                              "--campaign", c.id])
        a = {"number": n, "name": "azc-" + digest([c.fingerprint, n])[:28],
             "started_at": time.time(), "resources": asdict(resources), "job_id": None}
        if recovery is not None:
            a["automatic_recovery"] = True
        rec["attempts"].append(a)
        store.put("controllers", c.id, rec)
        a["job_id"] = scheduler.submit(name=a["name"], resources=resources, cwd=work,
                                      script=script, log=work / "controller.log",
                                      profile=profile["scheduler"], policy=config["policy"])
        store.put("controllers", c.id, rec)
        return {"job_id": a["job_id"], "state": "submitted", "existing": False}



def ensure_successor(store: Store, campaign_id: str, current_jid: str,
                     *, scheduler: Slurm | None = None) -> dict:
    """Provision at most one afterany controller successor per predecessor.

    A successor is submitted early, before significant analysis work, so a
    killed controller does not rely on a finalizer to restart its campaign.
    Each new controller provisions its next successor within the approved
    worst-case budget. Every intent is persisted before sbatch; uncertainty
    blocks instead of duplicating jobs.
    """
    scheduler = scheduler or scheduler_for(store)
    jid = job_id(current_jid)
    config = config_for(store)
    if direct(store, config):
        return {"successor": None, "reason": "persistent_direct_controller"}
    c = load_contract(store, campaign_id)
    if c.host != config["id"]:
        raise Blocked("Wrong campaign host")
    with store.transaction("launch-" + digest(c.id)[:24]):
        rec = store.get("controllers", c.id, {"attempts": []})
        attempts = rec["attempts"]
        parent_index = next((i for i, a in enumerate(attempts)
                             if a.get("job_id") == jid), None)
        if parent_index is None:
            raise Blocked("Controller job is not registered to this campaign")
        if parent_index < len(attempts) - 1:
            child = attempts[parent_index + 1]
            if not child.get("job_id"):
                found = scheduler.find_submission(child["name"], child["started_at"])
                if not found:
                    raise Blocked("Successor submission unresolved")
                child["job_id"] = found
                store.put("controllers", c.id, rec)
            return {"successor": child["job_id"], "existing": True}
        current = store.get("states", c.id, {})
        if current.get("status") in {"technical_complete", "failed", "cancelled",
                                     "blocked", "paused"}:
            return {"successor": None, "reason": "campaign finished"}
        allocated = Runner(store, c, config, scheduler).spend()
        cpu, gpu = allocated
        res = c.controller
        qc_cpu, qc_gpu = Runner(store, c, config, scheduler).qc_reserved()
        if (cpu + res.cpus * res.minutes + qc_cpu > c.max_cpu_minutes
            or gpu + res.gpus * res.minutes + qc_gpu > c.max_gpu_minutes):
            return {"successor": None, "reason": "approved controller budget exhausted"}
        profile = store.get("host", "profile")
        if not profile:
            raise Blocked("No verified infrastructure profile")
        scheduler.validate(res, profile["scheduler"], config["policy"])
        n = len(attempts) + 1
        work = store.root / "controller_scripts" / c.id / f"{n:04d}"
        work.mkdir(parents=True, exist_ok=False)
        script = work / "controller.sh"
        write_script(script, [config["python"], "-m", "amazonia.cli",
                              "_controller", "--state", str(store.root),
                              "--campaign", c.id])
        attempt = {"number": n, "name": "azc-" + digest([c.fingerprint, n])[:28],
                   "started_at": time.time(), "resources": asdict(res),
                   "job_id": None, "depends_afterany": jid}
        attempts.append(attempt)
        store.put("controllers", c.id, rec)
        # Missing response or transport failure must be resolved from scheduler.
        attempt["job_id"] = scheduler.submit(
            name=attempt["name"], resources=res, cwd=work,
            script=script, log=work / "controller.log",
            profile=profile["scheduler"], policy=config["policy"],
            dependency=jid)
        store.put("controllers", c.id, rec)
        return {"successor": attempt["job_id"], "existing": False}


def reconcile_owner(store: Store, campaign_id: str,
                    *, scheduler: Slurm | None = None) -> bool:
    """Reclaim only a *confirmed terminal* previous controller's lock.

    Never infer the absence of a job from PID, timestamp or unavailable sacct.
    The journal lock must be supported by the configured shared filesystem.
    """
    scheduler = scheduler or scheduler_for(store)
    owner_dir = store.root / "owners" / ident(campaign_id)
    if not owner_dir.exists():
        return False
    with store.transaction("owner-recovery-" + digest(campaign_id)[:20]):
        if not owner_dir.exists():
            return False
        owner = read_json(owner_dir / "owner.json")
        if not isinstance(owner, dict):
            raise Blocked("Incomplete owner receipt: manual reconciliation required")
        previous = owner.get("tmux_job_id" if direct(store) else "slurm_job_id")
        if not previous:
            raise Blocked("Owner receipt has no verified execution ID; manual reconciliation required")
        previous = job_id(previous)
        known = store.get("controllers", campaign_id, {"attempts": []})["attempts"]
        if not any(a.get("job_id") == previous for a in known):
            raise Blocked("Owner job is not a registered controller")
        status = scheduler.status(previous)
        if not status.terminal:
            raise Blocked("Owner is active or scheduler evidence is unavailable")
        # The prior process has ended; no automatic takeover based on time.
        # A killed submitter can leave the host admission lock behind as well.
        # Only the same confirmed-terminal controller can release its own lock.
        capacity = store.root / "locks" / "host-job-capacity"
        holder = read_json(capacity / "owner.json")
        field = "tmux_job_id" if direct(store) else "slurm_job_id"
        if (isinstance(holder, dict) and holder.get(field) == owner.get(field)
                and owner.get("pid") is not None and holder.get("pid") == owner["pid"]):
            (capacity / "owner.json").unlink()
            capacity.rmdir()
        (owner_dir / "owner.json").unlink()
        owner_dir.rmdir()
        from .storage import fsync_dir
        fsync_dir(owner_dir.parent)
        return True
