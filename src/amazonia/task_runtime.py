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
    "executing means started, failed means stopped before any effect, "
    "needs_reconciliation means the result is uncertain, and completed requires a receipt. "
    "Reconcile missing scheduler responses before retrying. "
    "State the outcome of the last execution or check, and keep a working result rather than "
    "replace it with an untested one. "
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


# Receipt statuses (actions.py) that mean the approved action did not succeed.
RECEIPT_FAILURES = frozenset({"failed", "needs_reconciliation"})
# A null exit code with one of these statuses means "not finished yet", not a failure.
UNFINISHED = frozenset({"idle", "starting", "running"})


def _is_receipt(result):
    """An action receipt as Actions.receipt (and action_history result) presents it."""
    return isinstance(result, dict) and {"id", "action", "status"} <= result.keys() \
        and isinstance(result["status"], str)


def _code_failed(result):
    for key in ("exit_code", "returncode"):
        if key in result:
            code = result[key]
            if type(code) is int:
                return code != 0
            if code is None:
                return None if result.get("status") in UNFINISHED else True
            return None  # e.g. SLURM's "0:0": accounting of earlier work, not a run here
    return None


def execution_failed(result):
    """True or False for an execution outcome; None for any other result.

    - An execution result is a dict with an integer or null `exit_code` or `returncode` at its
      top level. Null means the run did not finish, unless its `status` says it is still idle,
      starting or running. A string such as SLURM's "0:0" does not count.
    - An action receipt counts when its status is failed or needs_reconciliation (failed), or
      when it is completed and its result has a boolean `passed` or an execution exit code.
    """
    if _is_receipt(result):
        if result["status"] in RECEIPT_FAILURES:
            return True
        inner = result.get("result")
        if result["status"] != "completed" or not isinstance(inner, dict):
            return None
        if isinstance(inner.get("passed"), bool):
            return not inner["passed"]
        return _code_failed(inner)
    return _code_failed(result) if isinstance(result, dict) else None


def observe_tool(task, name, arguments, *, error=None, result=None, ran=False):
    """Track failed identical calls and the last execution outcome without logging inputs.

    `ran` is True when the capability itself raised (not a rejected call). If that capability
    returned an execution result earlier in the turn, its failure is the last execution.
    """
    key = digest([name, arguments])
    prior = task.get("last_failure", {})
    if error:
        count = 1 + (prior.get("count", 0) if prior.get("key") == key else 0)
        task["last_failure"] = {"key": key, "tool": name, "code": error, "count": count}
        if ran and name in task.get("execution_tools", ()):
            task["last_execution"] = {"tool": name, "failed": True}
        advance(task, "recovering")
    else:
        task.pop("last_failure", None)
        failed = execution_failed(result)
        if failed is not None:
            # A later result that is not an execution outcome leaves this record alone.
            task["last_execution"] = {"tool": name, "failed": failed}
            tools = task.setdefault("execution_tools", [])
            if not _is_receipt(result) and name not in tools:
                tools.append(name)
        # A subsequent read (e.g. action_history) cannot approve a proposal.
        if name == "propose" or task.get("last_success") == "propose":
            task["approval_pending"] = True
        task["last_success"] = name
        advance(task, "awaiting_approval" if task.get("approval_pending") else "acting", evidence=name)


def finish_turn(state, result):
    """A model answer proves only that a reply was produced, never that an effect succeeded.

    Cut outputs are flagged on the task before this runs (egin_step). A cut final reply
    (`reply_truncated`) stays unverified with the reply criterion unmet; a turn in which a
    cut tool call still ran is unverified, or blocked when it reached a tool that is not a
    replay-safe read. These take precedence over awaiting_approval; a pending proposal is
    still listed."""
    task = state["task"]
    if result["status"] != "done":
        if result["status"] != "running":
            advance(task, "blocked")
        return
    done = [ev for ev in result["events"] if isinstance(ev, dict) and ev.get("type") == "done"]
    if not done or not isinstance(done[-1].get("text"), str):
        raise Blocked("Egin completion lacks a confirmed answer")
    cut = bool(task.get("reply_truncated"))
    phase = ("blocked" if task.get("last_failure") or task.get("cut_unsafe_dispatch") else
             "unverified" if cut or task.get("cut_tool_calls_dispatched") else "completed")
    if task.get("last_execution", {}).get("failed"):
        # Flagged, never rewritten: the reply follows a failed last execution in this turn.
        task["reply_after_failed_execution"] = True
    if task.get("approval_pending") or task.get("last_success") == "propose":
        phase = "awaiting_approval" if phase == "completed" else phase
    advance(task, phase, evidence="turn_reply_truncated" if cut else "turn_reply",
            satisfied=[] if cut else ["reply"])
    return done[-1]["text"]
