"""Approved, lightweight compute-node checks before expensive SLURM work.

The preflight is a separate small Slurm job. It cannot authorize or submit the
production job. Only the controller can do that, after scheduler success and
receipt verification. HPC preflight is NOT an OS security sandbox.
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

from .storage import Blocked, Store, contained, digest, write_json
from .process import run


def tests_digest(step):
    return digest({"tests": step.preflight_tests, "argv": step.argv,
                   "software_environment": step.software_environment})


def runtime_key(step, rec):
    """Bind passing checks to the same tool runtime as the production job."""
    alternative = rec.get("next_dependency_recovery")
    return {"environment": step.software_environment,
            "recovery": alternative}


def receipt_matches(campaign, step, rec, preflight, receipt=None):
    if receipt is None:
        receipt = rec.get("verified_preflight")
    if not isinstance(receipt, dict):
        return False
    checks = receipt.get("checks")
    if (not isinstance(checks, list) or len(checks) != len(step.preflight_tests)
            or any(not isinstance(actual, dict)
                   or actual.get("argv") != expected
                   or actual.get("passed") is not True
                   or actual.get("exit_code") != 0
                   for actual, expected in zip(checks, step.preflight_tests))):
        return False
    return (
        receipt.get("campaign_fingerprint") == campaign.fingerprint
        and receipt.get("step") == step.id
        and receipt.get("tests_sha256") == tests_digest(step)
        and receipt.get("runtime") == runtime_key(step, rec)
        and receipt.get("job_id") == preflight.get("job_id")
        and receipt.get("passed") is True
    )


def run_step_preflight(store: Store, campaign_id: str, step_id: str) -> dict:
    """Execute an immutable set of approved checks in a small compute allocation."""
    from .campaign import load_contract
    from .discovery import compute_only
    from .remote import config_for
    from .software import validated_invocation
    from .dependency_recovery import command_for_rule
    compute_only()
    config = config_for(store)
    campaign = load_contract(store, campaign_id)
    step = next((x for x in campaign.steps if x.id == step_id), None)
    if (campaign.host != config["id"] or step is None or step.kind != "command"
            or not step.preflight_tests or not step.preflight_resources):
        raise Blocked("No approved compute-node preflight for this step")
    job_id = os.environ.get("SLURM_JOB_ID", "")
    name = os.environ.get("SLURM_JOB_NAME")
    if not job_id.isdigit():
        raise Blocked("Preflight requires a real Slurm job identity")
    # The scheduler and our durable intent may become visible out of order.
    for _ in range(15):
        state = store.get("states", campaign.id, {})
        rec = state.get("steps", {}).get(step.id, {})
        attempt = (rec.get("preflights") or [{}])[-1]
        if (rec.get("status") != "preflight_active"
                or name != attempt.get("name")
                or attempt.get("job_id") not in (None, job_id)):
            raise Blocked("Preflight job does not match a current, approved attempt")
        if attempt.get("job_id") == job_id:
            break
        time.sleep(2)
    else:
        raise Blocked("Preflight submission remains unconfirmed")
    work = contained(Path(campaign.workspace),
                     Path("preflights") / step.id / f"check-{attempt['number']:03d}")
    if Path.cwd().resolve() != work or Path(attempt["work"]).resolve() != work:
        raise Blocked("Preflight is outside its immutable work directory")
    runtime = runtime_key(step, rec)
    if attempt.get("runtime") != runtime:
        raise Blocked("Preflight runtime changed since submission")
    checks = []
    remaining = step.preflight_resources.minutes * 60 - 10
    if remaining < 1:
        raise Blocked("Preflight allocation is too short")
    deadline = time.monotonic() + remaining
    for test in step.preflight_tests:
        time_left = int(deadline - time.monotonic())
        if time_left < 1:
            checks.append({"argv": test, "exit_code": None,
                           "passed": False, "reason": "approved walltime exhausted"})
            break
        try:
            if runtime["recovery"] is not None:
                command, evidence = command_for_rule(
                    store, step.software_recovery[runtime["recovery"]], test)
            elif step.software_environment:
                command = [*validated_invocation(store, step.software_environment), *test]
                evidence = {"environment": step.software_environment}
            else:
                command, evidence = test, {"environment": "site"}
            result = run(command, cwd=work, timeout=time_left, limit=100_000)
            passed = result.code == 0
            checks.append({"argv": test, "passed": passed, "exit_code": result.code,
                           "output_digest": digest([result.stdout, result.stderr]),
                           "runtime_evidence": evidence})
            if not passed:
                print(result.stderr[-3000:] or result.stdout[-3000:],
                      file=sys.stderr, flush=True)
                break
        except (Blocked, OSError, ValueError) as exc:
            checks.append({"argv": test, "passed": False, "reason": str(exc)[:500]})
            print(str(exc)[:500], file=sys.stderr, flush=True)
            break
    passed = len(checks) == len(step.preflight_tests) and all(c["passed"] for c in checks)
    receipt = {"passed": passed, "campaign_fingerprint": campaign.fingerprint,
               "step": step.id, "job_id": job_id,
               "tests_sha256": tests_digest(step), "runtime": runtime,
               "checks": checks, "scientifically_validated": False}
    write_json(work / "preflight-receipt.json", receipt)
    if not passed:
        raise Blocked("Preflight failed; production step is not authorized to launch")
    return receipt
