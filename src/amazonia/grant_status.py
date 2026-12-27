"""R39 F2.4: the model's mode and the owner's grants, for inspect_status overview.

Read-only and binding-safe: only the tool result changes, never a spec or an instruction.
It lists the grants that apply to this session (class grants and still-honoured legacy
`/mode inspect` grants), the F2.3 taint and the per-turn auto-run budget, without grant
ids, digests or paths. Every run is still checked by class_grants.find at propose and
execute; this view only explains the state.
"""
from __future__ import annotations

import time
from datetime import datetime, timezone

from . import autonomy, class_grants
from .action_effects import CLASSES, FLOOR
from .storage import Blocked

ACTIVE = "grants active; each run is still checked (taint, per-turn cap, conditions)"


def _iso(moment) -> str:
    return datetime.fromtimestamp(moment, timezone.utc).isoformat(timespec="seconds")


def _legacy(store, session, now):
    try:
        record = autonomy.local_inspection_grant(store, now)
    except Blocked:
        return []
    if not record or record.get("session") != session:
        return []
    return [{"classes": ["read"], "scope": "this session; inspect_local only (legacy /mode inspect)",
             "expires": _iso(record["expires_at"])}]


def overview(store, session, now=None) -> dict:
    from .user_turn import auto_runs_left, tainted
    moment = time.time() if now is None else now
    table = class_grants.table_digest()  # looked up at call time, as class_grants does
    current = [r for r in store.items(class_grants.COLLECTION) if class_grants._current(r, moment)]
    active = [r for r in current if r.get("table") == table]
    rows = [{"classes": r["classes"], "scope": "all sessions" if r["all_sessions"] else "this session",
             "expires": _iso(r["expires_at"])}
            for r in active if r["all_sessions"] or r["session"] == session]
    rows += _legacy(store, session, moment)
    try:
        workspace = "autonomous" if autonomy.workspace_grant(store) else "supervised"
    except Blocked:
        workspace = "invalid record; the owner must reinstall it in the terminal"
    return {"mode": ACTIVE if rows else "supervised", "grants": rows,
            "stale_grants": len(current) - len(active),
            "paused_until_next_message": tainted(store, session),
            "auto_runs_left_this_turn": auto_runs_left(store, session),
            "workspace_autonomy": workspace, "never_automatic": class_grants.never_automatic(),
            "how_to_grant": "Only the owner grants, in their own terminal, never in chat; /auto in "
                            "chat only explains this. You cannot grant yourself anything.",
            "grant_command": f"amazonia autonomy grant --class <class> --session {session} [--days N]"
                             " (or --all-sessions); classes: " + ", ".join(sorted(set(CLASSES) - FLOOR))}
