"""Scheduler admission and accounting for campaign compatibility checks."""
from __future__ import annotations

import time
from dataclasses import asdict
from pathlib import Path

from .models import Resources, Step
from .slurm import ACTIVE, write_script
from .storage import Blocked, contained, digest


def submit_preflight(runner, step: Step, rec: dict):
    """Reserve and submit a small, explicitly budgeted compatibility check."""
    from .preflight import runtime_key
    resources = step.preflight_resources
    from .capacity import ADMISSION_WAIT_SECONDS, assert_capacity
    with runner.store.transaction("host-job-capacity", wait=ADMISSION_WAIT_SECONDS):
        try:
            assert_capacity(runner.store, runner.config, runner.scheduler)
        except Blocked as exc:
            if "capacity is exhausted" in str(exc):
                return
            raise
        cpu, gpu = runner.spend()
        qc_cpu, qc_gpu = runner.qc_reserved()
        production = Resources(**rec["next_resources"]) if rec["status"] == "retry" else step.resources
        if (cpu + qc_cpu + resources.cpus * resources.minutes
                + production.cpus * production.minutes > runner.c.max_cpu_minutes
                or gpu + qc_gpu + resources.gpus * resources.minutes
                + production.gpus * production.minutes > runner.c.max_gpu_minutes):
            rec["status"] = "failed"
            rec["reason"] = "Insufficient campaign budget for compute preflight"
            runner.save()
            return
        runner.scheduler.validate(resources, runner.profile(), runner.config["policy"])
        number = len(rec.get("preflights", [])) + 1
        work = contained(Path(runner.c.workspace), Path("preflights") / step.id / f"check-{number:03d}")
        if work.exists():
            raise Blocked("Existing preflight attempt requires reconciliation")
        work.mkdir(parents=True)
        script = work / ".amazonia-preflight.sh"
        command = [runner.config["python"], "-m", "amazonia.cli", "_preflight",
                   "--state", str(runner.store.root), "--campaign", runner.c.id,
                   "--step", step.id]
        write_script(script, command)
        name = "azp-" + digest([runner.c.fingerprint, step.id, number])[:28]
        check = {"number": number, "name": name, "started_at": time.time(),
                 "resources": asdict(resources), "work": str(work),
                 "runtime": runtime_key(step, rec),
                 "dependency_recovery": rec.get("next_dependency_recovery"),
                 "status": "submitting", "job_id": None}
        rec.setdefault("preflights", []).append(check)
        rec["status"] = "preflight_active"
        runner.save("running")
        check["job_id"] = runner.scheduler.submit(
            name=name, resources=resources, cwd=work, script=script,
            log=work / ".amazonia-preflight.log", profile=runner.profile(),
            policy=runner.config["policy"])
        check["status"] = "submitted"
        runner.save()

def poll_preflight(runner, step: Step, rec: dict):
    """Accept only successful scheduler accounting and matching checks."""
    from .preflight import receipt_matches
    from .storage import read_json
    check = rec["preflights"][-1]
    if not check.get("job_id"):
        found = runner.scheduler.find_submission(check["name"], check["started_at"])
        if not found:
            raise Blocked("Uncertain preflight submission; reconcile first")
        check["job_id"] = found
        runner.save()
    status = runner.scheduler.status(check["job_id"])
    check["scheduler_state"] = status.state
    check["exit_code"] = status.exit_code
    check["source"] = status.source
    unresolved = not status.terminal and status.state not in ACTIVE
    check["unknown_streak"] = check.get("unknown_streak", 0) + 1 if unresolved else 0
    runner.save()
    if check["unknown_streak"] >= 3:
        raise Blocked("Preflight accounting unresolved; production remains blocked")
    if not status.terminal:
        return
    check["status"] = "terminal"
    receipt = read_json(Path(check["work"]) / "preflight-receipt.json", {})
    if status.success and receipt_matches(runner.c, step, rec, check, receipt):
        rec["verified_preflight"] = receipt
        rec["status"] = "pending" if not rec.get("attempts") else "retry"
    else:
        # Retry only explicit, preapproved missing-dependency alternatives.
        # A successfully completed scheduler job with a malformed receipt is
        # NOT an opportunity to install new software.
        alternative = None
        if status.state == "FAILED" and step.software_recovery:
            from .dependency_recovery import choose
            alternative = choose(step.software_recovery,
                                 Path(check["work"]) / ".amazonia-preflight.log",
                                 rec.get("preflights", []))
        if alternative is not None and len(rec["preflights"]) < step.max_attempts:
            rule = step.software_recovery[alternative]
            install_minutes = ((rule["recipe"]["timeout"] + 59) // 60 + 1
                               if "recipe" in rule else 0)
            if install_minutes + 1 <= step.preflight_resources.minutes:
                check["recovery_reason"] = "approved missing dependency"
                rec["next_dependency_recovery"] = alternative
                rec["status"] = "retry" if rec.get("attempts") else "pending"
            else:
                rec["status"] = "failed"
                rec["reason"] = "Approved installation exceeds preflight allocation"
        else:
            rec["status"] = "failed"
            rec["reason"] = "Compute preflight failed or receipt invalid; production not submitted"
    runner.save()
