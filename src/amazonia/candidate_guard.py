"""Standalone Home memory candidate commit guard.

This module is intentionally not wired to a capability. A future caller must
create ``LiveCandidateContext`` from the current in-process user turn and keep
it only until that turn or continuation window closes.
"""
from __future__ import annotations

from dataclasses import dataclass

from . import notes, user_turn
from .candidate_validation import validate_candidate

REFUSED = {"accepted": False, "reason": "candidate_refused"}
RECONCILE = {
    "accepted": False,
    "reason": "write_uncertain",
    "message": "The note write may have completed. Read the note and its revision before trying again.",
}


@dataclass(frozen=True)
class LiveCandidateContext:
    """Ephemeral authority copied from the owning live Home turn."""

    session: str
    ordinal: int
    raw_input: str
    active_project: str


def commit_candidate(home, context, parameters):
    """Validate and attempt one note write under approvals-before-memory locks.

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
            row = user_turn._row(store, context.session)
            if (type(row.get("turn")) is not int or row["turn"] != context.ordinal
                    or type(row.get("at")) not in (int, float)
                    or not isinstance(context.raw_input, str)
                    or user_turn.tainted(store, context.session)
                    or user_turn.outside_result_in_turn(store, context.session)):
                return dict(REFUSED)
            if not user_turn.take_auto_run(store, context.session, "memory_candidate"):
                return dict(REFUSED)
            try:
                written = notes.apply(home.vault, request)
            except Exception:  # noqa: BLE001 - any post-reservation writer failure may be ambiguous
                return dict(RECONCILE)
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
