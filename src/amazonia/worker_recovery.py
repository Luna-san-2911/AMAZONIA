"""Recover only worker boundaries with matching durable intent and evidence."""
from pathlib import Path
from uuid import uuid4

from .coding_checks import require_current, snapshot
from .storage import Blocked, read_json


def worker_turn(store, run_key, cursor, agent, prompt, timeout, *, checkpoint_key=None, renew=False):
    """run_key names the worker_runs record; checkpoint_key the run's Egin checkpoint (default run_key).

    renew (the owner's terminal /resume only) gives a saved turn with a spent budget one new bounded slice.
    """
    if cursor["status"] != "model_turn":
        cursor.update(status="model_turn", turn_id=uuid4().hex)
        store.put("worker_runs", run_key, cursor)
    else:
        state = store.get("egin_sessions", checkpoint_key or run_key, {})
        if not cursor.get("turn_id") or state.get("worker_turn_id") != cursor["turn_id"]:
            raise Blocked("Missing matching model checkpoint. Reconcile this turn")
        if state.get("status") == "done" and not state.get("inflight"):
            events = state["events"][state["turn_event_start"]:]
            done = [event for event in events if isinstance(event, dict) and event.get("type") == "done"]
            if not done or not isinstance(done[-1].get("text"), str):
                raise Blocked("Missing committed model response")
            return {"text": done[-1]["text"], "stats": state["stats"], "turn_events": events}
        prompt = None
    agent.worker_turn_id = cursor["turn_id"]
    options = {"timeout": timeout}
    if getattr(agent, "autonomous_steps", None):
        options["max_steps"] = agent.autonomous_steps
    if renew and prompt is None:
        options["renew_exhausted"] = True
    return agent.turn(prompt, **options)


def confirmed_check(store, work, cursor, budget, git):
    receipt = store.get("worktree_checks", work["id"], {})
    checks = receipt.get("checks", [])
    commands = [check.get("argv") for check in checks]
    passed = receipt.get("passed")
    complete = commands == budget.tests and all(check.get("passed") is True for check in checks)
    ordinary_failure = (
        bool(checks) and commands == budget.tests[:len(checks)]
        and all(check.get("passed") is True for check in checks[:-1])
        and checks[-1].get("passed") is False
        and type(checks[-1].get("exit_code")) is int and 0 < checks[-1]["exit_code"] < 125
    )
    artifact_failure = complete and any(item.get("passed") is False
                                        for item in receipt.get("artifacts", []))
    eligible_failure = (passed is False and receipt.get("infrastructure_failure") is False
                        and (ordinary_failure or artifact_failure))
    if (not cursor.get("attempt") or receipt.get("attempt") != cursor["attempt"]
            or receipt.get("repair_round") != cursor["index"]
            or receipt.get("verification_sha256") != cursor["baseline"]
            or not receipt.get("worktree_unchanged_during_tests")
            or any(receipt.get(k) != v for k, v in cursor["candidate"].items())
            or not (passed is True and complete or eligible_failure)
            or (budget.reproduction and receipt.get("reproduction_evidence") !=
                cursor.get("reproduction", {}).get("evidence"))
            or not isinstance(receipt.get("evidence"), str)
            or read_json(Path(receipt["evidence"])) != receipt):
        raise Blocked("Existing worker test is unresolved. Reconcile before continuing")
    root = Path(work["path"])
    if passed:
        require_current(root, receipt, git)
    elif snapshot(root, git) != cursor["candidate"]:
        raise Blocked("Candidate changed after failed tests. Reconcile before continuing")
    return receipt
