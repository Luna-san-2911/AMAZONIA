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
               store: Store | None = None, run_id: str = "",
               gate_receipt_sha256: str = ""):
    """Run only a trusted isolated benchmark prepared and reviewed by operator.

    Shinka's max_api_costs is a soft reservation cap, not a hard spend limit.
    Require an external budget enforcement/isolation wrapper for actual runs.
    This function is intended to execute INSIDE that trusted wrapper, not chat.
    """
    import os
    if os.environ.get("AMAZONIA_EVOLUTION_ISOLATED") != "1":
        raise Blocked("Evolution must execute in an independently verified isolated benchmark environment")
    # A spoofable environment marker is never sufficient to authorize work.
    # Workers must be linked to one durable, gateway-attested Home launch.
    if store is None or not run_id or not gate_receipt_sha256:
        raise Blocked("Evolution worker requires a registered certified launch")
    # Claim the single-use worker lease atomically before the first API call.
    # A repeated _evolve invocation with the same run ID cannot double-spend.
    with store.transaction("evolution-worker-" + digest(policy.id)[:24]):
        run_record = store.get("evolution_runs", ident(run_id))
        reservation = store.get("evolution_budget_reservations", policy.id)
        if (not isinstance(run_record, dict) or not isinstance(reservation, dict)
                or run_record.get("status") != "executing"
                or run_record.get("policy") != policy.id
                or run_record.get("policy_digest") != digest(asdict(policy))
                or run_record.get("worker_model") != model
                or run_record.get("seed_sha256") != expected_seed_hash
                or run_record.get("evaluator_sha256") != expected_evaluator_hash
                or run_record.get("gate_receipt_sha256") != gate_receipt_sha256
                or reservation.get("run") != run_id
                or reservation.get("reserved_usd") != policy.max_api_cost
                or reservation.get("reserved_evaluations") != policy.max_evaluations):
            raise Blocked("Evolution worker launch is not authorized by the certified budget reservation")
        run_record["status"] = "worker_running"
        run_record["worker_claimed_at"] = time.time()
        store.put("evolution_runs", run_id, run_record)
    task_root = Path(task_root).resolve(strict=True)
    seed = contained(task_root, "initial.py")
    evaluator = contained(task_root, "evaluate.py")
    if checksum(seed) != expected_seed_hash or checksum(evaluator) != expected_evaluator_hash:
        raise Blocked("Seed/evaluator changed since approval")
    from shinka.core import ShinkaEvolveRunner, EvolutionConfig
    from shinka.database import DatabaseConfig
    from shinka.launch import LocalJobConfig
    results = task_root / "results"
    runner = ShinkaEvolveRunner(
        evo_config=EvolutionConfig(init_program_path=str(seed), results_dir=str(results),
                                   num_generations=min(policy.max_generations, policy.max_evaluations),
                                   llm_models=[model], max_api_costs=policy.max_api_cost,
                                   embedding_model=None, meta_rec_interval=None,
                                   task_sys_msg=policy.objective,
                                   enable_controlled_oversubscription=False),
        job_config=LocalJobConfig(eval_program_path=str(evaluator)),
        db_config=DatabaseConfig(), max_evaluation_jobs=1, max_proposal_jobs=1, max_db_workers=1)
    runner.run()
    if (checksum(evaluator) != expected_evaluator_hash
            or checksum(seed) != expected_seed_hash):
        raise Blocked("Protected evaluator/seed changed; reject all candidates")
    return {"results": str(results), "status": "candidate_evaluation_complete",
            "promotion": "requires independent holdout validation and review"}



def launch_experiment(store: Store, *, policy_id: str, task_root: str,
                      model: str, expected_seed_hash: str,
                      expected_evaluator_hash: str, timeout: int = 3600) -> dict:
    """Run one explicitly authorized experiment in an external isolation harness.

    The operator-supplied wrapper must enforce network credential isolation,
    filesystem/process quotas, and a genuinely hard API spend limit. No
    fallback to unisolated execution, and no automatic candidate promotion.
    """
    import json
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
              "started_at": time.time(), "gate_receipt_sha256": gate_receipt_sha256}
    from .installation import evolution_python
    worker_model = model
    env = None
    if model.startswith(("ollama-cloud:", "ollama-local:", "openai:", "anthropic:")):
        from .worker_models import shinka_model
        from .managed_code import clean_environment
        worker_model, credentials = shinka_model(model)
        env = clean_environment()
        env.update(credentials)
    intent["worker_model"] = worker_model
    argv = [wrapper, str(root), evolution_python(store), "-I", "-m", "amazonia.cli", "_evolve",
            "--state", str(store.root), "--policy", policy_id,
            "--task-root", str(root), "--model", worker_model,
            "--seed", expected_seed_hash, "--evaluator", expected_evaluator_hash,
            "--run-id", job_id, "--gate", gate_receipt_sha256]
    with store.transaction("evolution"):
        if any(x.get("policy") == policy_id and x.get("status") in {"executing", "needs_reconciliation"}
               for x in store.items("evolution_runs")):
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
    try:
        result = run(argv, cwd=root, timeout=timeout, limit=4_000_000, env=env)
        if result.code:
            raise Blocked("Evolution worker exited nonzero; inspect isolated logs")
        # ShinkaEvolve may print progress; the final receipt is a JSON line.
        receipts = []
        for line in result.stdout.splitlines():
            try:
                value = json.loads(line)
            except ValueError:
                continue
            if isinstance(value, dict) and value.get("status") == "candidate_evaluation_complete":
                receipts.append(value)
        if len(receipts) != 1:
            raise Blocked("Missing or ambiguous experiment completion receipt")
        claimed = store.get("evolution_runs", job_id, {})
        if (claimed.get("status") != "worker_running"
                or claimed.get("gate_receipt_sha256") != gate_receipt_sha256
                or not isinstance(claimed.get("worker_claimed_at"), (int, float))):
            raise Blocked("Evolution worker did not confirm the certified one-time execution lease")
        if (checksum(root / "evaluate.py") != expected_evaluator_hash
                or checksum(root / "initial.py") != expected_seed_hash):
            raise Blocked("Protected evaluator or seed changed after the experiment")
        intent.update(status="candidates_unverified", finished_at=time.time(),
                      receipt=receipts[0], stderr_tail=result.stderr[-2000:])
        with store.transaction("evolution"):
            store.put("evolution_runs", job_id, intent)
            updated = store.get("evolution_policies", policy_id)
            if updated and digest(updated["policy"]) == intent["policy_digest"]:
                updated["last_review"] = time.time()
                updated["next_review"] = time.time() + policy.interval_hours * 3600
                store.put("evolution_policies", policy_id, updated)
        from .telemetry import report_event
        report_event(store, "evolution", policy_id, status="candidates_unverified",
                     metrics={"wall_seconds": round(time.time() - intent["started_at"], 4),
                              "evaluations_ceiling": policy.max_evaluations})
        return {"id": job_id, "status": "candidates_unverified",
                "promotion": "independent validation and draft PR required"}
    except Exception as exc:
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
