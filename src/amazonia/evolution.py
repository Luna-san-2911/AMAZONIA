"""Home-owned directed evolution policy and ShinkaEvolve adapter.

No scheduled execution without a live/authorized scheduler. No automatic
promotion: candidates are evidence, never production releases.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, asdict
from pathlib import Path
from .storage import Store, Blocked, contained, ident, checksum, digest

TARGETS = {"core", "code", "scout", "evolution", "runtime", "skills"}
MODEL_PREFIXES = ("ollama-cloud:", "ollama-local:", "openai:", "anthropic:")


@dataclass(frozen=True)
class EvolutionPolicy:
    id: str
    target: str
    objective: str
    interval_hours: int
    max_generations: int
    max_api_cost: float
    max_evaluations: int
    enabled: bool = True

    def __post_init__(self):
        ident(self.id)
        if self.target not in TARGETS or not self.objective.strip():
            raise ValueError("Specify a supported target and direction")
        for k in ("interval_hours", "max_generations", "max_evaluations"):
            if type(getattr(self,k)) is not int or getattr(self,k) <= 0:
                raise ValueError("Positive integer evolution limits required")
        import math
        if not math.isfinite(self.max_api_cost) or self.max_api_cost <= 0:
            raise ValueError("Positive finite cost budget required")


def save_policy(store: Store, policy: EvolutionPolicy):
    with store.transaction("evolution"):
        old = store.get("evolution_policies", policy.id, {})
        if old:
            if old["policy"] != asdict(policy):
                raise Blocked("Evolution policy ID is immutable; create a new approved policy")
            return old
        rec = {"policy": asdict(policy), "last_review": None,
               "next_review": time.time() if policy.enabled else None}
        store.put("evolution_policies", policy.id, rec)
    return rec

def set_policy_enabled(store: Store, policy_id: str, enabled: bool) -> dict:
    """A separate human-approved operational pause/resume, not policy mutation."""
    key = ident(policy_id)
    if type(enabled) is not bool:
        raise ValueError("Evolution enable/disable must be an explicit boolean")
    with store.transaction("evolution"):
        rec = store.get("evolution_policies", key)
        if not rec:
            raise Blocked("Unknown evolution policy")
        if enabled and not rec["policy"]["enabled"]:
            raise Blocked("An originally disabled policy requires a newly approved policy")
        state = {"enabled": enabled, "changed_at": time.time(),
                 "policy_sha256": __import__("amazonia.storage", fromlist=["digest"]).digest(rec["policy"])}
        store.put("evolution_controls", key, state)
    return {"policy_id": key, "enabled": enabled, "current_runs_not_cancelled": True}

def policy_active(store: Store, policy: EvolutionPolicy) -> bool:
    control = store.get("evolution_controls", policy.id)
    return policy.enabled and (control is None or control.get("enabled") is True)



def due_policies(store: Store, now: float | None = None):
    now = time.time() if now is None else now
    return [r for r in store.items("evolution_policies")
            if policy_active(store, EvolutionPolicy(**r["policy"]))
            and r["next_review"] is not None and r["next_review"] <= now]


def engine_evidence(path: Path) -> dict:
    """Import an explicitly exported Engine report, not a fictitious private API."""
    from .storage import read_json
    if path.stat().st_size > 500_000:
        raise Blocked("Engine evidence exceeds size limit")
    value = read_json(path)
    if not isinstance(value, dict):
        raise ValueError("Expected JSON evidence object")
    return {"status": "imported_unverified", "source": str(path),
            "sha256": checksum(path), "report": value}


def run_shinka(policy: EvolutionPolicy, task_root: Path, *, model: str,
               expected_evaluator_hash: str, expected_seed_hash: str,
               work: Path | None = None, run_id: str = "",
               gate_receipt_sha256: str = ""):
    """Run only a trusted isolated benchmark prepared and reviewed by operator.

    Shinka's max_api_costs is a soft reservation cap, not a hard spend limit.
    Require an external budget enforcement/isolation wrapper for actual runs.
    This function executes INSIDE that wrapper and is given no Home store
    path: its lease is a file in a private directory (R38 P5.7). Only a
    separate-uid or container wrapper keeps it from opening the store anyway.
    """
    import os
    from .evolution_worker import claim, results_path
    if os.environ.get("AMAZONIA_EVOLUTION_ISOLATED") != "1":
        raise Blocked("Evolution must execute in an independently verified isolated benchmark environment")
    # A spoofable environment marker is never sufficient to authorize work.
    # Workers must be linked to one durable, gateway-attested Home launch.
    if work is None or not run_id or not gate_receipt_sha256:
        raise Blocked("Evolution worker requires a registered certified launch")
    # Claim the single-use worker lease atomically before the first API call.
    # A repeated _evolve invocation with the same run ID cannot double-spend.
    lease = claim(work)
    if (lease.get("run_id") != run_id
            or lease.get("policy_digest") != digest(asdict(policy))
            or lease.get("worker_model") != model
            or lease.get("seed_sha256") != expected_seed_hash
            or lease.get("evaluator_sha256") != expected_evaluator_hash
            or lease.get("gate_receipt_sha256") != gate_receipt_sha256
            or lease.get("reserved_usd") != policy.max_api_cost
            or lease.get("reserved_evaluations") != policy.max_evaluations):
        raise Blocked("Evolution worker launch is not authorized by the certified budget reservation")
    task_root = Path(task_root).resolve(strict=True)
    seed = contained(task_root, "initial.py")
    evaluator = contained(task_root, "evaluate.py")
    if checksum(seed) != expected_seed_hash or checksum(evaluator) != expected_evaluator_hash:
        raise Blocked("Seed/evaluator changed since approval")
    from shinka.core import ShinkaEvolveRunner, EvolutionConfig
    from shinka.database import DatabaseConfig
    from shinka.launch import LocalJobConfig
    results = Path(results_path(task_root))
    # Candidates run under the evaluator shim: the model key in this worker's
    # environment is not inherited by model-generated code. The key stays in
    # os.environ because ShinkaEvolve reads api_key_env by name when it calls.
    from . import evolution_eval
    os.environ[evolution_eval.EVALUATOR_ENV] = str(evaluator)
    runner = ShinkaEvolveRunner(
        evo_config=EvolutionConfig(init_program_path=str(seed), results_dir=str(results),
                                   num_generations=min(policy.max_generations, policy.max_evaluations),
                                   llm_models=[model], max_api_costs=policy.max_api_cost,
                                   embedding_model=None, meta_rec_interval=None,
                                   task_sys_msg=policy.objective,
                                   enable_controlled_oversubscription=False),
        job_config=LocalJobConfig(eval_program_path=str(Path(evolution_eval.__file__).resolve())),
        db_config=DatabaseConfig(), max_evaluation_jobs=1, max_proposal_jobs=1, max_db_workers=1)
    runner.run()
    if (checksum(evaluator) != expected_evaluator_hash
            or checksum(seed) != expected_seed_hash):
        raise Blocked("Protected evaluator/seed changed; reject all candidates")
    from .evolution_worker import COMPLETE, PROMOTION
    return {"results": str(results), "status": COMPLETE, "promotion": PROMOTION}



def worker_main(work) -> dict:
    """Entry point of ``amazonia _evolve --work DIR`` inside the operator wrapper."""
    from .evolution_worker import LEASE, MAX_LEASE, RESULT, read_small
    from .storage import write_json
    work = Path(work).resolve(strict=True)
    lease = read_small(work / LEASE, MAX_LEASE)
    if not isinstance(lease, dict) or not isinstance(lease.get("policy"), dict):
        raise Blocked("Evolution worker lease is missing or malformed")
    result = run_shinka(EvolutionPolicy(**lease["policy"]), Path(lease["task_root"]),
                        model=lease["worker_model"], expected_seed_hash=lease["seed_sha256"],
                        expected_evaluator_hash=lease["evaluator_sha256"], work=work,
                        run_id=lease["run_id"], gate_receipt_sha256=lease["gate_receipt_sha256"])
    write_json(work / RESULT, {"run_id": lease["run_id"], **result})
    return result


def launch_experiment(store: Store, *, policy_id: str, task_root: str,
                      model: str, expected_seed_hash: str,
                      expected_evaluator_hash: str, timeout: int = 3600) -> dict:
    """Run one explicitly authorized experiment in an external isolation harness.

    The operator-supplied wrapper must enforce network credential isolation,
    filesystem/process quotas, and a genuinely hard API spend limit. No
    fallback to unisolated execution, and no automatic candidate promotion.
    """
    import os
    import uuid
    from .process import run
    from .storage import checksum, digest
    policy_id = ident(policy_id)
    rec = store.get("evolution_policies", policy_id)
    if not rec:
        raise Blocked("Unknown evolution policy")
    policy = EvolutionPolicy(**rec["policy"])
    if not policy_active(store, policy):
        raise Blocked("Evolution policy is disabled or paused")
    if model.startswith("byok:"):
        raise Blocked("Generic BYOK is for Egin; ShinkaEvolve requires a separately certified provider")
    if not model.startswith(MODEL_PREFIXES):
        raise Blocked("Name the evolution model with its provider prefix (" + ", ".join(MODEL_PREFIXES)
                      + "); unprefixed models are refused so no unrelated credential reaches the worker")
    if not model.strip() or len(model) > 120 or not isinstance(timeout, int) or not 60 <= timeout <= 21600:
        raise ValueError("Model or execution walltime not approved")
    root = Path(task_root).expanduser().resolve(strict=True)
    if not root.is_dir():
        raise Blocked("Evolution task root is not a directory")
    for name, expected in (("initial.py", expected_seed_hash),
                           ("evaluate.py", expected_evaluator_hash)):
        p = root / name
        if p.is_symlink() or checksum(contained(root, p)) != expected:
            raise Blocked("Evolution source/evaluator hash mismatch")
    wrapper = os.environ.get("AMAZONIA_EVOLUTION_SANDBOX")
    if not wrapper or not Path(wrapper).is_absolute() or not os.access(wrapper, os.X_OK):
        raise Blocked("Verified external budget-enforcing evolution sandbox required")
    from . import evolution_worker as worker
    isolation = worker.isolation_mode()
    # Never accept a path or environment marker as an enforcement guarantee.
    # An external trusted certifier must attest the exact wrapper, model,
    # immutable evaluation inputs, hard spending ceiling and network isolation.
    from .evolution_gate import verify_gate
    gate_receipt_sha256 = verify_gate(
        store, policy=policy, model=model, wrapper=Path(wrapper),
        seed_sha256=expected_seed_hash, evaluator_sha256=expected_evaluator_hash)
    job_id = "e-" + uuid.uuid4().hex
    intent = {"id": job_id, "policy": policy_id, "policy_digest": digest(rec["policy"]),
              "task_root": str(root), "seed_sha256": expected_seed_hash,
              "evaluator_sha256": expected_evaluator_hash,
              "model": model, "timeout": timeout, "status": "executing",
              "started_at": time.time(), "gate_receipt_sha256": gate_receipt_sha256,
              "declared_isolation": isolation,
              "same_uid_risk": isolation == worker.SAME_UID_RISK}
    from .installation import evolution_python
    from .worker_models import shinka_model  # at most the approved key; same delivery as before
    worker_model, credentials = shinka_model(model)
    intent["worker_model"] = worker_model
    lease = {"run_id": job_id, "policy": rec["policy"], "policy_digest": intent["policy_digest"],
             "worker_model": worker_model, "seed_sha256": expected_seed_hash,
             "evaluator_sha256": expected_evaluator_hash,
             "gate_receipt_sha256": gate_receipt_sha256, "task_root": str(root),
             "reserved_usd": policy.max_api_cost,
             "reserved_evaluations": policy.max_evaluations}
    python = evolution_python(store)
    with store.transaction("evolution"):
        if worker.run_unsettled(store, policy_id):
            raise Blocked("An evolution run requires reconciliation before another launch")
        # Reserve the entire approved allowance before starting any worker.
        # Until a trusted metering service exists, no unused allowance is
        # released on the basis of worker-reported costs.
        if store.get("evolution_budget_reservations", policy_id):
            raise Blocked("Campaign budget already reserved; new approved policy required")
        store.put("evolution_budget_reservations", policy_id,
                  {"run": job_id, "reserved_usd": policy.max_api_cost,
                   "reserved_evaluations": policy.max_evaluations,
                   "reserved_at": time.time()})
        store.put("evolution_runs", job_id, intent)
    work = None
    try:
        work = worker.prepare(store, lease)
        intent["worker_dir"] = str(work)
        with store.transaction("evolution"):
            store.put("evolution_runs", job_id, intent)
        env = worker.worker_environment(work, credentials)
        argv = [wrapper, str(root), python, "-I", "-m", "amazonia.cli", "_evolve",
                "--work", str(work)]
        result = run(argv, cwd=root, timeout=timeout, limit=4_000_000, env=env)
        claimed_at, receipt, error = worker.collect(work, lease)
        if claimed_at is not None:
            intent["worker_claimed_at"] = claimed_at
        if result.code:
            raise Blocked("Evolution worker exited nonzero; inspect isolated logs")
        if error:
            raise Blocked(error)
        if (checksum(root / "evaluate.py") != expected_evaluator_hash
                or checksum(root / "initial.py") != expected_seed_hash):
            raise Blocked("Protected evaluator or seed changed after the experiment")
        check = worker.isolation_check(work, isolation)
        done = (status := worker.settled_status(check)) == worker.TERMINAL_RUN
        intent.update(status=status, isolation_check=check, finished_at=time.time(),
                      receipt=receipt, stderr_tail=result.stderr[-2000:])
        if done:
            intent.pop("worker_dir", None)
        with store.transaction("evolution"):
            store.put("evolution_runs", job_id, intent)
            updated = store.get("evolution_policies", policy_id)
            if updated and digest(updated["policy"]) == intent["policy_digest"]:
                updated["last_review"] = time.time()
                updated["next_review"] = time.time() + policy.interval_hours * 3600
                store.put("evolution_policies", policy_id, updated)
        if done:
            worker.discard(work)  # else kept for reconciliation; promotion refused
        from .telemetry import report_event
        report_event(store, "evolution", policy_id, status=status,
                     metrics={"wall_seconds": round(time.time() - intent["started_at"], 4),
                              "evaluations_ceiling": policy.max_evaluations})
        return {"id": job_id, "status": status, "isolation_check": check, "promotion": (
            "independent validation and draft PR required" if done else "refused")}
    except Exception as exc:
        # The worker directory is kept for reconciliation; the budget stays reserved.
        intent.update(status="needs_reconciliation", error=str(exc)[:2000],
                      finished_at=time.time())
        store.put("evolution_runs", job_id, intent)
        from .telemetry import report_event
        report_event(store, "evolution", policy_id, status="needs_reconciliation",
                     metrics={"wall_seconds": round(time.time() - intent["started_at"], 4)})
        raise



def schedule_experiment(store: Store, *, policy_id: str, task_root: str,
                        model: str, expected_seed_hash: str,
                        expected_evaluator_hash: str, timeout: int = 3600):
    """Bind a preapproved immutable benchmark to a recurring policy.

    The OS scheduler must call tick_due(); this does not create an always-on
    process, change cron/systemd, or authorize a new objective.
    """
    from .storage import digest
    key = ident(policy_id)
    rec = store.get("evolution_policies", key)
    if not rec:
        raise Blocked("Unknown evolution policy")
    policy = EvolutionPolicy(**rec["policy"])
    if not policy_active(store, policy):
        raise Blocked("Evolution policy disabled or paused")
    path = Path(task_root).expanduser().resolve(strict=True)
    for name, expected in (("initial.py", expected_seed_hash),
                           ("evaluate.py", expected_evaluator_hash)):
        item = contained(path, name)
        if not item.is_file() or item.is_symlink() or checksum(item) != expected:
            raise Blocked("Benchmark does not match approved immutable inputs")
    if not model.strip() or not isinstance(timeout, int) or not 60 <= timeout <= 21600:
        raise ValueError("Invalid model or timeout")
    job = {"policy_id": key, "policy_digest": digest(rec["policy"]),
           "task_root": str(path), "model": model,
           "expected_seed_hash": expected_seed_hash,
           "expected_evaluator_hash": expected_evaluator_hash,
           "timeout": timeout, "state": "scheduled"}
    with store.transaction("evolution-schedule"):
        old = store.get("evolution_schedules", key)
        if old and old != job:
            raise Blocked("Different evolution schedule exists; explicit migration needed")
        if not old:
            store.put("evolution_schedules", key, job)
    return job


def tick_due(store: Store, *, now: float | None = None, max_runs: int = 1) -> list[dict]:
    """One bounded activation for an OS-scheduled user-authorized tick.

    Failures pause the schedule. No repeated API spending in an error loop.
    The wrapper must enforce a hard external budget; no automatic merge.
    """
    from .evolution_worker import run_unsettled
    from .storage import digest
    if not isinstance(max_runs, int) or not 1 <= max_runs <= 5:
        raise ValueError("Bounded tick only")
    out = []
    with store.transaction("evolution-tick"):
        for rec in due_policies(store, now=now):
            if len(out) >= max_runs:
                break
            policy_id = rec["policy"]["id"]
            schedule = store.get("evolution_schedules", policy_id)
            if not schedule or schedule["state"] != "scheduled":
                continue
            if run_unsettled(store, policy_id):
                schedule["state"] = "needs_reconciliation"
                schedule["error"] = "An earlier evolution run is not settled; reconcile it first"
                store.put("evolution_schedules", policy_id, schedule)
                continue
            if schedule["policy_digest"] != digest(rec["policy"]):
                schedule["state"] = "needs_reconciliation"
                schedule["error"] = "Policy has changed since schedule approval"
                store.put("evolution_schedules", policy_id, schedule)
                continue
            # Persist an activation lease before any API-costing work begins.
            schedule["state"] = "running"
            schedule["activated_at"] = time.time()
            store.put("evolution_schedules", policy_id, schedule)
            out.append(dict(schedule))
    results = []
    for schedule in out:
        policy_id = schedule["policy_id"]
        try:
            args = {k: schedule[k] for k in (
                "policy_id", "task_root", "model",
                "expected_seed_hash", "expected_evaluator_hash", "timeout")}
            result = launch_experiment(store, **args)
            with store.transaction("evolution-schedule"):
                latest = store.get("evolution_schedules", policy_id)
                latest["state"] = "budget_reserved"
                latest["last_run_id"] = result["id"]
                latest.pop("error", None)
                latest.pop("activated_at", None)
                store.put("evolution_schedules", policy_id, latest)
            results.append(result)
        except Exception as exc:
            with store.transaction("evolution-schedule"):
                latest = store.get("evolution_schedules", policy_id)
                latest["state"] = "needs_reconciliation"
                latest["error"] = str(exc)[:1000]
                store.put("evolution_schedules", policy_id, latest)
            results.append({"policy_id": policy_id, "status": "needs_reconciliation"})
    return results
