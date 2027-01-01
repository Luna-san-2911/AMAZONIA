"""Track requests, approvals, auto-run limits and egress taint for each user turn.

`propose` refuses an action whose folder declares a request rule (`requested_by`) unless the
current user turn passes that rule; a folder without any declaration is always refused until the
user confirms. When a turn starts, Home
(chat._prepare_prompt) classifies the raw user text and stores only the outcome under the
AMAZONIA session:
    {"requested": [...], "affirmed": bool, "at": ts, "turn": n, "consumed": [], "suggested": ""}
The raw text is never stored. Nothing the model supplies (a parameter, a reply, a tool
result) can set the record. An approval follow-up does not rewrite it, so a continuation
is judged against the user's own words.

- One proposal per gated action per user turn: a stored proposal consumes it.
- A refused gated action is remembered as `suggested`. On the next user turn only, a short
  affirmation ("yes", "go ahead", "dale" ...) counts as a request for that action alone.
  The model can set `suggested` only by having a proposal refused.

Without a record, the gated actions are refused.
"""
from __future__ import annotations

import time

from .action_registry import registry
from .storage import ident
from .tool_errors import ToolError

COLLECTION = "user_turns"

AUTO_RUNS_PER_TURN = 3
# Views of the action folders: `requested_by` gates a proposal, `cap_exempt` skips the per-turn count.
GATED_ACTIONS = registry().request_gates
CAP_EXEMPT = frozenset(registry().cap_exempt)
_AFFIRM = {"yes", "yeah", "ok", "okay", "sure", "go ahead", "do it", "please do",
           "sí", "si", "dale", "hazlo", "adelante"}


MESSAGE = ("Not requested by the user this turn; suggest it in your reply instead of "
           "proposing it. The user can then ask for it explicitly.")


def requested(action, text):
    """True unless `action` is gated and `text` does not ask for it."""
    test = GATED_ACTIONS.get(action)
    if test is None:
        return True
    folded = (text or "").casefold()
    return bool(folded.strip()) and test(folded)


def affirmation(text):
    return (text or "").casefold().strip(" \t\r\n.!¡?¿,") in _AFFIRM


def _row(store, session):
    row = store.get(COLLECTION, ident(session))
    return row if isinstance(row, dict) else {}


def record_user_turn(store, session, text):
    """Home only: classify the user text of the turn that is starting; store no text."""
    with store.transaction("approvals", wait=5):
        previous = _row(store, session)
        wanted = [a for a in sorted(GATED_ACTIONS) if requested(a, text)]
        affirmed = affirmation(text)
        if affirmed and previous.get("suggested") in GATED_ACTIONS and previous["suggested"] not in wanted:
            wanted.append(previous["suggested"])
        turn = previous.get("turn", 0)
        store.put(COLLECTION, ident(session), {
            "requested": wanted, "affirmed": affirmed, "at": time.time(),
            "turn": (turn if type(turn) is int else 0) + 1, "consumed": [], "suggested": ""})


def check_requested(store, session, action):
    """Raise OPERATION_BLOCKED for a gated action the current user turn does not ask for."""
    if action not in GATED_ACTIONS:
        return
    row = _row(store, session)
    if action in row.get("requested", []) and action not in row.get("consumed", []):
        return
    if row:
        store.put(COLLECTION, ident(session), {**row, "suggested": action})
    raise ToolError("OPERATION_BLOCKED", MESSAGE, retryable=False, action=action)


def consume(store, session, action):
    """A gated proposal was stored: no second one this turn."""
    if action in GATED_ACTIONS:
        row = _row(store, session)
        if row:
            store.put(COLLECTION, ident(session),
                      {**row, "consumed": sorted(set(row.get("consumed", [])) | {action})})


def take_auto_run(store, session, action=""):
    """Count one grant auto-run in this user turn; return False past AUTO_RUNS_PER_TURN.

    Call inside the approvals transaction. A new user turn resets the count; without a
    recorded turn the count still accumulates, so a looping model stays bounded.
    Only CAP_EXEMPT actions, proven local and cheap, are not counted, so
    reading files does not spend the cap. Every other action counts, including other
    `read`-class ones (visual_review calls a model, browser_check launches a browser) and a
    call that names no action; a code_task is one run whatever its worker reads.
    """
    if action in CAP_EXEMPT:
        return True
    row = _row(store, session)
    used = row.get("auto_runs", 0)
    used = used if type(used) is int and used >= 0 else AUTO_RUNS_PER_TURN
    if used >= AUTO_RUNS_PER_TURN:
        return False
    store.put(COLLECTION, ident(session), {**row, "auto_runs": used + 1})
    return True


def auto_runs_left(store, session) -> int:
    """Return the read-only count of grant auto-runs still allowed in this user turn."""
    used = _row(store, session).get("auto_runs", 0)
    used = used if type(used) is int and used >= 0 else AUTO_RUNS_PER_TURN
    return max(0, AUTO_RUNS_PER_TURN - used)


def has_turn(store, session) -> bool:
    """A user turn was recorded under this session name."""
    return bool(_row(store, session).get("turn"))



TAINTS = "user_turn_taints"  # Separate collection prevents user_turns read-modify-write loss.
OUTSIDE_RESULTS = "user_turn_outside_results"
OUTSIDE_SOURCE_LABELS = frozenset({
    "remote_reply", "review_result", "user_file", "user_note", "dynamic_skill_overlay",
    "freeform_activity", "receipt_result", "prompt_material", "outside_read",
})
UNRESUMED = "taint unavailable; not resumed"


def turn_started(store, session):
    """Return when the current user turn began, or None; this is the only field others read."""
    at = _row(store, session).get("at")
    return at if type(at) in (int, float) else None


def _turn(store, session):
    turn = _row(store, session).get("turn", 0)
    return turn if type(turn) is int else -1


def taint_after_egress(store, session, action):
    """Taint this user turn when an egress-query action is about to fetch outside text.

    Stored as {"turn": n} under the session in TAINTS, written under the approvals lock.
    It holds while n equals the current user turn, so the next user message
    (record_user_turn increments the turn) clears it. Set only here, server-side.
    """
    from .action_effects import effect_class
    if not session or effect_class(action) != "egress-query":
        return
    with store.transaction("approvals", wait=5):
        turn = _turn(store, session)
        store.put(TAINTS, ident(session), {"turn": turn})
        _write_outside_result(store, session, turn, "egress-query:" + action)


def _write_outside_result(store, session, turn, source):
    store.put(OUTSIDE_RESULTS, ident(session), {"turn": turn, "source": source})


def mark_outside_result(store, session, source):
    """Mark before an outside or mixed result can reach Home's model.

    Source callers must use one of OUTSIDE_SOURCE_LABELS (never result text) and
    call this before returning/inserting the result. A failure must stop delivery.
    This marker is learning-only and does not change grant or action taint policy.
    Callers must not already hold an approvals or memory transaction; the only
    nested order in this boundary is approvals then memory in candidate_guard.
    """
    if not session or not isinstance(source, str) or source not in OUTSIDE_SOURCE_LABELS:
        raise ToolError("OPERATION_BLOCKED", "Outside result could not be marked", retryable=False)
    with store.transaction("approvals", wait=5):
        turn = _turn(store, session)
        if turn < 1:
            raise ToolError("OPERATION_BLOCKED", "Outside result could not be marked", retryable=False)
        _write_outside_result(store, session, turn, source)


def outside_result_in_turn(store, session) -> bool:
    """Return whether this turn saw outside text; malformed or unreadable state refuses."""
    try:
        mark = store.get(OUTSIDE_RESULTS, ident(session))
        turn = _turn(store, session)
    except Exception:  # noqa: BLE001 - a missing safety record fails closed
        return True
    if turn < 1:
        return True
    if mark is None:
        return False
    return (not isinstance(mark, dict) or type(mark.get("turn")) is not int
            or not isinstance(mark.get("source"), str) or not mark["source"]
            or mark["turn"] == turn)


def tainted(store, session) -> bool:
    """Fetched text arrived in this user turn. An unreadable or damaged mark counts as tainted."""
    try:
        mark = store.get(TAINTS, ident(session))
    except Exception:  # noqa: BLE001 - fail closed
        return True
    if _turn(store, session) == -1:  # a damaged user_turns row: fail closed
        return True
    if mark is None:
        return False
    return (not isinstance(mark, dict) or type(mark.get("turn")) is not int
            or mark["turn"] == _turn(store, session))


def taint_before_dispatch(actions, rec, fresh):
    """Actions._finish: taint before any fetch. If that fails nothing was fetched: a fresh run
    fails terminally; a resumed one keeps its state and records why it did not continue."""
    try:
        taint_after_egress(actions.store, rec.get("session"), rec["action"])
    except Exception as exc:
        if fresh:
            actions._failed(rec, exc)
        else:
            earlier = rec.get("error")
            try:
                with actions.store.transaction("approvals", wait=5):
                    actions.store.put("proposals", rec["id"], {**rec, "error": UNRESUMED + (
                        "; earlier: " + str(earlier)[:1500] if earlier else "")})
            except Exception:  # noqa: BLE001 - keep the original exception
                pass
        raise  # the original exception
