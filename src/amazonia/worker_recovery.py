"""Recover only worker boundaries with matching durable intent and evidence."""
from pathlib import Path
from uuid import uuid4

from .coding_checks import require_current
from .storage import Blocked, read_json


def worker_turn(store, key, cursor, agent, prompt, timeout):
    if cursor["status"] != "model_turn":
        cursor.update(status="model_turn", turn_id=uuid4().hex)
        store.put("worker_runs", key, cursor)
    else:
        state = store.get("egin_sessions", key, {})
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
    return agent.turn(prompt, timeout=timeout)


def confirmed_check(store, work, cursor, budget, git):
    receipt = store.get("worktree_checks", work["id"], {})
    if (not cursor.get("attempt") or receipt.get("attempt") != cursor["attempt"]
            or not receipt.get("passed") or receipt.get("repair_round") != cursor["index"]
            or receipt.get("verification_sha256") != cursor["baseline"]
            or not receipt.get("worktree_unchanged_during_tests")
            or any(receipt.get(k) != v for k, v in cursor["candidate"].items())
            or [c.get("argv") for c in receipt.get("checks", []) if c.get("passed")] != budget.tests
            or read_json(Path(receipt["evidence"])) != receipt):
        raise Blocked("Existing worker test is unresolved. Reconcile before continuing")
    require_current(Path(work["path"]), receipt, git)
    return receipt
