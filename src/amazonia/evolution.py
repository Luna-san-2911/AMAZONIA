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
    task_root = task_root.resolve(strict=True)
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
    if checksum(evaluator) != expected_evaluator_hash:
        raise Blocked("Protected evaluator changed; reject all candidates")
    return {"results": str(results), "status": "candidate_evaluation_complete",
            "promotion": "requires independent holdout validation and review"}
