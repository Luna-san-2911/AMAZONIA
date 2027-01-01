"""A pending proposal expires when read; no background job changes proposal state.

The window is `proposal_expiry_hours` in home-config.json (24 by default; a missing,
non-numeric or non-positive value uses the default). Only status `pending` expires: a
proposal that started (executing, completed, failed, needs_reconciliation) never does, so
reconciliation is unaffected. The record is never rewritten or deleted: it stays `pending`
on disk, is shown as "expired", cannot be approved and can still be rejected.

A record without a numeric `created_at` (every release so far writes one; this covers
hand-edited or damaged records) has an unknown age. It is not silently approved or
dropped: it is shown as "expired (age unknown)" and only reject is allowed.
"""
from __future__ import annotations

import time

from .storage import read_json
from .tool_errors import ToolError

DEFAULT_HOURS = 24
CONFIG_KEY = "proposal_expiry_hours"
EXPIRED, UNKNOWN_AGE = "expired", "expired (age unknown)"
clock = time.time  # tests inject a clock


def window(store) -> float:
    """The expiry window in seconds, from home-config.json in the Home state directory."""
    try:
        value = read_json(store.root / "home-config.json", {}).get(CONFIG_KEY, DEFAULT_HOURS)
    except (OSError, ValueError, AttributeError):
        value = DEFAULT_HOURS
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not value > 0:
        value = DEFAULT_HOURS
    return float(value) * 3600.0


def state(store, rec, *, limit=None):
    """EXPIRED, UNKNOWN_AGE or None (not expired, or not pending)."""
    if not isinstance(rec, dict) or rec.get("status") != "pending":
        return None
    created = rec.get("created_at")
    if isinstance(created, bool) or not isinstance(created, (int, float)):
        return UNKNOWN_AGE
    return EXPIRED if clock() - created > (window(store) if limit is None else limit) else None


def shown_status(store, rec, *, limit=None):
    return state(store, rec, limit=limit) or rec.get("status")


def live(store, rows):
    """The rows that are not expired (one config read for the whole list)."""
    limit = window(store)
    return [row for row in rows if state(store, row, limit=limit) is None]


def require_known(rec):
    """Refuse a proposal whose action this version no longer has; nothing runs and reject stays allowed."""
    from .action_registry import registry
    name = rec.get("action")
    if registry().actions.get(name) is None:
        raise ToolError("OPERATION_BLOCKED",
                        f"Proposal {rec.get('id')} uses the action {name}, which this version of AMAZONIA "
                        "no longer has. Nothing was run. Reject it.",
                        retryable=False, action=name, next=f"reject {rec.get('id')}")


def require_fresh(store, rec):
    """Refuse approval of an expired pending proposal; reject stays allowed."""
    require_known(rec)
    found = state(store, rec)
    if found:
        raise ToolError("OPERATION_BLOCKED",
                        f"Proposal {rec.get('id')} is {found} and cannot be approved; reject it and "
                        "propose it again if it is still wanted", retryable=False, state=found,
                        proposal_id=rec.get("id"), next=f"reject {rec.get('id')}")
