"""Durable task state shared by turn, approval and worker checkpoints.

The owner commits this record atomically with its own effect cursor. It contains
references and hashes, never tool output, credentials or a second prompt log.
"""
from .storage import Blocked, digest


# Shared by interactive Home and opt-in model evaluations. Keep these meanings
# aligned with durable proposal states and the independent coding receipts.
REPORTING_GUIDANCE = (
    "Lead with the requested status or next step. Honor short response formats. "
    "Use the recorded action lifecycle: pending means proposed and awaiting approval, "
    "executing means started, needs_reconciliation means the result is uncertain, "
    "and completed requires a receipt. Reconcile missing scheduler responses before retrying. "
    "Use the same terms as the runtime. Diagnostic checks give early feedback only. "
    "Final tests are the complete approved suite run independently by the harness after "
    "the last edit. Only a passing receipt for that exact worktree proves verification. "
    "If the receipt is missing, report what remains to run. Scientific acceptance is separate. "
    "For a question about one required step, answer in one sentence."
)


def task_state(objective, *, constraints, criteria):
    return {"version": 1, "objective_sha256": digest(objective), "constraints": constraints,
            "pending": list(criteria), "phase": "planning", "steps": 0, "evidence": [],
            "recoveries": 0, "history": ["planning"]}


def advance(task, phase, *, evidence=None, satisfied=()):
    if phase not in {"planning", "acting", "verifying", "recovering", "blocked",
                     "awaiting_approval", "completed", "unverified"}:
        raise ValueError("Unknown task phase")
    if task["phase"] == "completed":
        raise Blocked("Completed task is immutable")
    pending = [item for item in task["pending"] if item not in satisfied]
    if satisfied and not evidence:
        raise Blocked("Task criteria require evidence")
    if phase == "completed" and pending:
        raise Blocked("Task still has unmet criteria")
    task.update(phase=phase, pending=pending, steps=task["steps"] + 1)
    if task["history"][-1] != phase:
        task["history"] = (task["history"] + [phase])[-32:]
    if phase == "recovering":
        task["recoveries"] += 1
    if evidence:
        task["evidence"] = (task["evidence"] + [evidence])[-16:]
    return task


def next_step(task, *, passed, infrastructure_failure, remaining):
    """Fail closed for uncertain effects. Only ordinary check failures permit edits."""
    if infrastructure_failure:
        return "blocked"
    if passed:
        return "completed" if not task["pending"] else "verifying"
    return "recovering" if remaining > 0 else "blocked"


def observe_tool(task, name, arguments, *, error=None):
    """Track failed identical calls across process steps without logging inputs."""
    key = digest([name, arguments])
    prior = task.get("last_failure", {})
    if error:
        count = 1 + (prior.get("count", 0) if prior.get("key") == key else 0)
        task["last_failure"] = {"key": key, "tool": name, "code": error, "count": count}
        advance(task, "recovering")
    else:
        task.pop("last_failure", None)
        # A subsequent read (e.g. action_history) cannot approve a proposal.
        if name == "propose" or task.get("last_success") == "propose":
            task["approval_pending"] = True
        task["last_success"] = name
        advance(task, "awaiting_approval" if task.get("approval_pending") else "acting", evidence=name)


def finish_turn(state, result):
    """A model answer proves only that a reply was produced, never that an effect succeeded."""
    task = state["task"]
    if result["status"] != "done":
        if result["status"] != "running":
            advance(task, "blocked")
        return
    done = [ev for ev in result["events"] if isinstance(ev, dict) and ev.get("type") == "done"]
    if not done or not isinstance(done[-1].get("text"), str):
        raise Blocked("Egin completion lacks a confirmed answer")
    phase = "blocked" if task.get("last_failure") else "completed"
    if task.get("approval_pending") or task.get("last_success") == "propose":
        phase = "awaiting_approval" if phase == "completed" else phase
    advance(task, phase, evidence="turn_reply", satisfied=["reply"])
    return done[-1]["text"]
