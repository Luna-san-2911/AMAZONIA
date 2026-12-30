"""Read continuation limits, slice usage and the checkpoint ledger."""
from __future__ import annotations

from .autonomy import default_limits
from .storage import ident
from .task_ledger import USAGE, ledger

STEPS_PER_SLICE = 30  # agent.turn's default max_steps: the most model steps one slice can take


def checkpoint_key(store, session, egin_session=None):
    """This session's Egin checkpoint, resolved as `amazonia sessions` binds it."""
    if egin_session:
        return ident(egin_session)
    row = store.get("interactive_sessions", ident(session))
    alias = row.get("egin_id") if isinstance(row, dict) else None
    return ident(alias) if isinstance(alias, str) else None


def usage(store, session):
    """The continuation usage record of a session; {} when none or unreadable."""
    try:
        row = store.get(USAGE, session) or {}
    except Exception:  # noqa: BLE001 - the ledger must never fail on usage
        return {}
    return row if isinstance(row, dict) else {}


def _count(store, session, key):
    used = usage(store, session).get(key, 0)
    return used if type(used) is int and used >= 0 else 0


def step_usage(store, session):
    """Model steps charged to this session's continuation slices (upper bound per slice)."""
    return _count(store, session, "steps")


def slice_usage(store, session):
    """Continuation slices run in this session so far; 0 when none or the record is unreadable."""
    return _count(store, session, "slices")


def status(store, session, route_status=None):
    """The `continuation` and `ledger` parts of inspect_status overview: result content only.

    `continuation` is the default limits for this session with the slices used so far, or null;
    `ledger` is task_ledger's bounded view of this session's checkpoint. Never raises: a status
    read must not fail on a missing or unreadable record.
    """
    try:
        limits = default_limits(store, session)
    except Exception:  # noqa: BLE001 - an unreadable record reads as no limits
        limits = None
    continuation = None
    if limits is not None:
        continuation = {"slices": limits.slices, "hours": limits.hours, "steps_per_slice": STEPS_PER_SLICE,
                        "slices_used": slice_usage(store, session)}
        if route_status is not None:
            try:
                allowed, reason = route_status(limits)
            except Exception as exc:  # noqa: BLE001 - overview remains available
                allowed, reason = False, f"route unreadable: {type(exc).__name__}"
            continuation.update(allowed=allowed, reason=reason)
    try:
        state = store.get("egin_sessions", checkpoint_key(store, session)) or {}
        found = ledger(state, store, session)
    except Exception:  # noqa: BLE001 - an unreadable checkpoint has an empty ledger
        found = ledger({}, store, session)
    return {"continuation": continuation, "ledger": found}
