"""F1.4: reduces unrequested proposals; approval remains the control.

`propose` refuses register_project, register_remote_project, prepare_learning_update,
learn_instinct and (F2.2) remember and register_input unless the current user turn asks for them. When a turn starts, Home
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

The classifier is a conservative keyword heuristic, not intent understanding. It fails
closed: no record, or no matching words, refuses the gated actions.
"""
from __future__ import annotations

import re
import time

from .storage import ident
from .tool_errors import ToolError

COLLECTION = "user_turns"

_NOUN = r"(projects?|repos?|repositor(?:y|ies)|remotes?|workspaces?|folders?|dirs?|directory|directories" \
        r"|proyectos?|repositorios?|carpetas?|directorios?)"
_ADD = re.compile(r"\b(add|create|track|onboard|import|set ?up|agrega\w*|a[ñn]ade\w*|crea\w*)\s+(\S+\s+){0,2}"
                  + _NOUN + r"\b")
_REGISTER_FORMS = ("register", "registered", "registering", "registration", "registrar", "registra",
                   "registre", "registralo", "regístralo", "registro")
_LEARN = re.compile(r"\b(learn\w*|remember\w*|aprend\w*|recuerd\w*|keep (it |this |that )?in mind"
                    r"|save (it |this |that )?as an? (rule|skill|lesson|instinct)"
                    r"|update (yourself|your (skills?|instincts?|rules?)))\b")
_KEEP = re.compile(r"\b(remember\w*|keep (it |this |that )?in mind|note (this|that|it) down|recuerda\w*)\b")
AUTO_RUNS_PER_TURN = 3
CAP_EXEMPT = frozenset({"inspect_local"})  # F3.4: local, bounded file reads only
_AFFIRM = {"yes", "yeah", "ok", "okay", "sure", "go ahead", "do it", "please do",
           "sí", "si", "dale", "hazlo", "adelante"}


def _near(word, target):
    """Edit distance of at most 1 (one substitution, insertion or deletion)."""
    if abs(len(word) - len(target)) > 1:
        return False
    i = j = edits = 0
    while i < len(word) and j < len(target):
        if word[i] == target[j]:
            i, j = i + 1, j + 1
            continue
        edits += 1
        if edits > 1:
            return False
        if len(word) > len(target):
            i += 1
        elif len(word) < len(target):
            j += 1
        else:
            i, j = i + 1, j + 1
    return edits + (len(word) - i) + (len(target) - j) <= 1


def _register(folded):
    words = re.findall(r"\w+", folded)
    if any(w.startswith("reg") and w != "registry" and any(_near(w, t) for t in _REGISTER_FORMS)
           for w in words):
        return True
    return bool(_ADD.search(folded))


GATED_ACTIONS = {
    "register_project": _register,
    "register_remote_project": _register,
    "prepare_learning_update": lambda folded: bool(_LEARN.search(folded)),
    "learn_instinct": lambda folded: bool(_LEARN.search(folded)),
    "remember": lambda folded: bool(_KEEP.search(folded)),
    "register_input": _register,
}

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
    """F2.2: count one grant auto-run in this user turn; False past AUTO_RUNS_PER_TURN.

    Call inside the approvals transaction. A new user turn resets the count; without a
    recorded turn the count still accumulates, so a looping model stays bounded.
    F3.4: only CAP_EXEMPT actions, proven local and cheap, are not counted (dogfood
    r39-coder spent the cap on inspect_local). Every other action counts, including other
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
    """F2.4: read-only count of grant auto-runs still allowed in this user turn."""
    used = _row(store, session).get("auto_runs", 0)
    used = used if type(used) is int and used >= 0 else AUTO_RUNS_PER_TURN
    return max(0, AUTO_RUNS_PER_TURN - used)


def has_turn(store, session) -> bool:
    """A user turn was recorded under this session name."""
    return bool(_row(store, session).get("turn"))



TAINTS = "user_turn_taints"  # F2.3: own collection, so no user_turns read-modify-write drops it
UNRESUMED = "taint unavailable; not resumed"


def turn_started(store, session):
    """When the current user turn began (R39 deep fix 5), or None: the only field others read."""
    at = _row(store, session).get("at")
    return at if type(at) in (int, float) else None


def _turn(store, session):
    turn = _row(store, session).get("turn", 0)
    return turn if type(turn) is int else -1


def taint_after_egress(store, session, action):
    """F2.3: an egress-query action is about to fetch outside text; taint this user turn.

    Stored as {"turn": n} under the session in TAINTS, written under the approvals lock.
    It holds while n equals the current user turn, so the next user message
    (record_user_turn increments the turn) clears it. Set only here, server-side.
    """
    from .action_effects import effect_class
    if not session or effect_class(action) != "egress-query":
        return
    with store.transaction("approvals", wait=5):
        store.put(TAINTS, ident(session), {"turn": _turn(store, session)})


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
