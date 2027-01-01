"""Guarded Home memory candidate commit for an authenticated live Egin callback."""
from __future__ import annotations

from contextlib import nullcontext
from dataclasses import dataclass, field, replace
import threading

from . import notes, user_turn
from .candidate_validation import validate_candidate

REFUSED = {"accepted": False, "reason": "candidate_refused"}
RECONCILE = {
    "accepted": False,
    "reason": "write_uncertain",
    "message": "The note write may have completed. Read the note and its revision before trying again.",
}


def candidate_guidance(store, session):
    """Describe the candidate envelope only for an untainted live turn."""
    if user_turn.outside_result_in_turn(store, session) or user_turn.tainted(store, session):
        return ""
    return (
        "\n\nFor a clearly stated lasting preference or correction in the original "
        "researcher message, you may propose memory_candidate with project "
        "(blank for shared), name, type, description, text, and support containing "
        "start and end. Use zero-based Unicode character offsets into the original "
        "message, end exclusive, spanning the complete statement. Paraphrase the "
        "lesson without quoting it or including credentials. Manual remember "
        "still requires terminal approval."
    )


@dataclass(frozen=True)
class LiveCandidateContext:
    """Ephemeral authority copied from the owning live Home turn."""

    session: str
    ordinal: int
    raw_input: str
    active_project: str
    home: object = field(default=None, compare=False, repr=False)
    owner_token: object = field(default=None, compare=False, repr=False)
    held: object = field(default=None, compare=False, repr=False)
    owner_lock: object = field(default=None, compare=False, repr=False)
    native_session: str = ""
    step_id: str = ""
    call_id: str = ""

    def for_native_call(self, native_session, step_id, call_id, held):
        return replace(self, native_session=native_session, step_id=step_id,
                       call_id=call_id, held=held)


def begin_live_context(home, agent, session, ordinal, raw_input, active_project):
    """Bind one original Home input to its process-local frontend owner."""
    owner_token = object()
    context_box = {}
    owner_lock = threading.RLock()

    def held():
        cancelled = getattr(agent, "cancelled", None)
        return (getattr(agent, "_candidate_owner", None) is owner_token
                and getattr(agent, "_live_candidate_context", None) is context_box.get("context")
                and not (callable(cancelled) and cancelled()))

    context = LiveCandidateContext(session, ordinal, raw_input, active_project,
                                   home=home, owner_token=owner_token, held=held,
                                   owner_lock=owner_lock)
    context_box["context"] = context
    agent._candidate_owner = owner_token
    agent._live_candidate_context = context
    return context


def clear_live_context(agent, expected=None):
    """Drop process-only current-turn authority unless a continuation still owns it."""
    current = getattr(agent, "_live_candidate_context", None)
    if current is None:
        return
    lock = getattr(current, "owner_lock", None)
    with lock if lock is not None else nullcontext():
        if expected is not None and current is not expected:
            return
        if getattr(agent, "_live_candidate_context", None) is current:
            agent._live_candidate_context = None
            agent._candidate_owner = None


def commit_candidate(home, context, parameters):
    """Validate and attempt one note write under approvals-before-owner-before-memory locks.

    The context is never persisted. Every refusal is content-free. A slot is
    reserved immediately before the single C1 writer call and is not refunded
    after any writer exception because its commit status may be ambiguous.
    """
    if not isinstance(context, LiveCandidateContext) or not context.session:
        return dict(REFUSED)
    store = home.store
    try:
        candidate_result = validate_candidate(
            parameters, raw_input=context.raw_input,
            turn_ordinal=context.ordinal, active_project=context.active_project,
        )
        if not candidate_result.get("accepted"):
            return dict(REFUSED)
        candidate = candidate_result["candidate"]
        request = {**candidate, "operation": "save"}
        # C1's check is read-only. It catches malformed note state and obvious
        # duplicate/capacity conflicts before the one-shot budget reservation.
        notes.check(home.vault, request)
        with store.transaction("approvals", wait=5):
            with context.owner_lock if context.owner_lock is not None else nullcontext():
                row = user_turn._row(store, context.session)
                if (type(row.get("turn")) is not int or row["turn"] != context.ordinal
                        or type(row.get("at")) not in (int, float)
                        or not isinstance(context.raw_input, str)
                        or (context.held is not None and not context.held())
                        or (any((context.native_session, context.step_id, context.call_id))
                            and not all((context.native_session, context.step_id, context.call_id)))
                        or user_turn.tainted(store, context.session)
                        or user_turn.outside_result_in_turn(store, context.session)):
                    return dict(REFUSED)
                if not user_turn.take_auto_run(store, context.session, "memory_candidate"):
                    return dict(REFUSED)
                try:
                    written = notes.apply(home.vault, request)
                except Exception:  # noqa: BLE001 - any post-reservation writer failure may be ambiguous
                    return dict(RECONCILE)
                if context.home is home:
                    lines = getattr(home, "note_lines", None)
                    if lines is None:
                        lines = home.note_lines = {}
                    lines.setdefault(context.session, []).append(written["line"])
                return {
                    "accepted": True,
                    "operation": written["operation"],
                    "project": written["project"],
                    "name": written["name"],
                    "revision": written["revision"],
                    "line": written["line"],
                }
    except Exception:  # noqa: BLE001 - damaged state or lock failure refuses closed
        return dict(REFUSED)
