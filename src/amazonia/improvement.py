"""Select the lightest improvement mechanism before launching an agent.

No unrestricted 'agent improving itself'. ShinkaEvolve is only appropriate
when an immutable measurable benchmark supports candidate comparison.
LangSmith Engine is optional external diagnostic evidence, not a mandatory
nested agent or authority to change scientific contracts.
"""
from __future__ import annotations
from dataclasses import dataclass, asdict
from typing import Literal

Problem = Literal["bug", "behavior", "performance", "architecture", "research", "unknown"]
Method = Literal["pi", "shinka", "diagnose", "review"]

@dataclass(frozen=True)
class Improvement:
    problem: Problem
    objective: str
    measurable: bool = False
    benchmark_verified: bool = False
    repeated_failures: bool = False
    protected_science: bool = False
    requires_human_review: bool = True
    budget_approved: bool = False

    def __post_init__(self):
        if self.problem not in ("bug", "behavior", "performance", "architecture", "research", "unknown"):
            raise ValueError("Unsupported improvement problem")
        if not isinstance(self.objective, str) or not self.objective.strip() or len(self.objective) > 8000:
            raise ValueError("Bounded improvement objective required")

def select_method(candidate: Improvement) -> dict:
    # Protected scientific objectives must not be optimized as if they were
    # implementation variables. Human review precedes all proposed changes.
    if candidate.protected_science:
        method: Method = "review"
        reason = "Protected scientific objective; independent scientific and human review required"
    elif candidate.problem == "behavior" and candidate.repeated_failures:
        method = "diagnose"
        reason = "Inspect local behavioral evidence; Engine diagnostics are optional"
    elif (candidate.problem == "performance" and candidate.measurable
          and candidate.benchmark_verified and candidate.budget_approved):
        method = "shinka"
        reason = "Approved measurable, reproducible benchmark permits bounded candidate search"
    elif candidate.problem in ("bug", "architecture", "performance"):
        method = "pi"
        reason = "Prefer one bounded coding context; profile or add tests before costly search"
    else:
        method = "review"
        reason = "Gather evidence before choosing a coding or optimization strategy"
    return {"method": method, "reason": reason,
            "human_review": True, "production_promotion": False,
            "github_review_required": True, "entire_trail_optional": True,
            "diagnostic_engine_optional": method == "diagnose"}
