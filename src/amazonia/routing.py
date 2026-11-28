"""Task-shape policy: not a prediction of universal agent scaling."""
from dataclasses import dataclass
from typing import Literal

Role = Literal["core", "code", "scout", "evolution"]


@dataclass(frozen=True)
class TaskShape:
    kind: Literal["status", "conversation", "code", "research", "review", "evolution"]
    independent_parts: int = 1
    sequential: bool = True
    tool_heavy: bool = False
    isolated_context: bool = False
    specialized: bool = False
    review_required: bool = False


@dataclass(frozen=True)
class Route:
    role: Role | None
    workers: int
    review: bool
    reason: str


def route(task: TaskShape, worker_budget: int = 3) -> Route:
    if worker_budget < 1 or task.independent_parts < 1:
        raise ValueError("Positive worker and part counts required")
    if task.kind == "status":
        return Route(None, 0, False, "Deterministic operation")
    role = {"conversation": "core", "code": "code", "research": "scout",
            "review": "scout", "evolution": "evolution"}[task.kind]
    # No agent fan-out for sequential state, heavy tool interaction, or tasks
    # without demonstrated independence. A fresh reviewer is a subsequent stage.
    fanout = (task.kind == "research" and not task.sequential and not task.tool_heavy
              and task.independent_parts > 1)
    count = min(task.independent_parts, worker_budget) if fanout else 1
    reason = ("Independent evidence streams; centrally synthesize"
              if fanout else "One coherent reasoning context")
    if task.isolated_context or task.specialized:
        reason += "; isolated specialist context"
    return Route(role, count, task.review_required, reason)
