"""Home-owned directed evolution policy and ShinkaEvolve adapter.

No scheduled execution without a live/authorized scheduler. No automatic
promotion: candidates are evidence, never production releases.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, asdict
from pathlib import Path
from .storage import Store, Blocked, contained, ident, checksum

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
        rec = {"policy": asdict(policy), "last_review": old.get("last_review"),
               "next_review": time.time() if policy.enabled else None}
        store.put("evolution_policies", policy.id, rec)
    return rec


def due_policies(store: Store, now: float | None = None):
    now = time.time() if now is None else now
    return [r for r in store.items("evolution_policies") if r["policy"]["enabled"]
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
               expected_evaluator_hash: str, expected_seed_hash: str):
    """Run only a trusted isolated benchmark prepared and reviewed by operator.

    Shinka's max_api_costs is a soft reservation cap, not a hard spend limit.
    Require an external budget enforcement/isolation wrapper for actual runs.
    This function is intended to execute INSIDE that trusted wrapper, not chat.
    """
    import os
    if os.environ.get("AMAZONIA_EVOLUTION_ISOLATED") != "1":
        raise Blocked("Evolution must execute in an independently verified isolated benchmark environment")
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
    import sys
    import uuid
    from .process import run
    from .storage import checksum, digest
    policy_id = ident(policy_id)
    rec = store.get("evolution_policies", policy_id)
    if not rec:
        raise Blocked("Unknown evolution policy")
    policy = EvolutionPolicy(**rec["policy"])
    if not policy.enabled:
        raise Blocked("Evolution policy is disabled")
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
    job_id = "e-" + uuid.uuid4().hex
    intent = {"id": job_id, "policy": policy_id, "policy_digest": digest(rec["policy"]),
              "task_root": str(root), "seed_sha256": expected_seed_hash,
              "evaluator_sha256": expected_evaluator_hash,
              "model": model, "timeout": timeout, "status": "executing",
              "started_at": time.time()}
    with store.transaction("evolution"):
        store.put("evolution_runs", job_id, intent)
    argv = [wrapper, str(root), sys.executable, "-m", "amazonia.cli", "_evolve",
            "--state", str(store.root), "--policy", policy_id,
            "--task-root", str(root), "--model", model,
            "--seed", expected_seed_hash, "--evaluator", expected_evaluator_hash]
    try:
        result = run(argv, cwd=root, timeout=timeout, limit=4_000_000)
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
        return {"id": job_id, "status": "candidates_unverified",
                "promotion": "independent validation and draft PR required"}
    except Exception as exc:
        intent.update(status="needs_reconciliation", error=str(exc)[:2000],
                      finished_at=time.time())
        store.put("evolution_runs", job_id, intent)
        raise
