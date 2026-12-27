"""`amazonia turn-queue clear`: move a stopped queue row into history so the chat can be enqueued again.

Terminal only: no Home action and no model tool calls this. It never touches the Egin
checkpoint or a proposal. The history copy is written first and the row removed second;
the history key is derived from the row, so a re-run after a crash between the two finds
the same copy, keeps it as written, and finishes the removal.
"""
import os
import time

from .session_registry import refuse_unfinished
from .storage import Blocked, digest, fsync_dir, ident, local_lock

HISTORY = "turn_queue_history"
CLEARABLE = frozenset({"completed", "cancelled", "blocked"})
# Blocked reasons recorded before any slice step ran (or with its reservation refunded).
# Every other blocked reason, including one this release does not know, may hide an effect.
NO_EFFECT = frozenset({"cumulative_limit_reached", "route_no_longer_covered", "clock_moved_backwards",
                       "checkpoint_changed", "checkpoint_or_cost_limit_unavailable", "checkpoint_cannot_migrate"})


def needs_reconciliation(row):
    return row.get("status") == "blocked" and row.get("reason") not in NO_EFFECT


def history_key(session, row):
    return session + "-" + digest(row)[:24]


def _refuse(store, session, row, reconciled):
    """Raise unless the row may be cleared; return whether its slice may have had an effect."""
    if row is None:
        raise Blocked("No queue record")
    status = row.get("status")
    if status == "running":
        raise Blocked("A queued slice is marked running: run `amazonia turn-queue show " + session
                      + "` to record it as interrupted, reconcile it with /work, then clear")
    if status in {"queued", "paused"}:
        raise Blocked("The queue row is " + status + ": run `amazonia turn-queue cancel " + session
                      + "` first" + (" (or pause it)" if status == "queued" else ""))
    if status not in CLEARABLE:
        raise Blocked("Unknown queue status; inspect the row with `amazonia turn-queue show " + session + "`")
    uncertain = needs_reconciliation(row)
    if uncertain and not reconciled:
        raise Blocked("The last slice may have had an effect (" + str(row.get("reason"))
                      + "): reconcile it with /work in `amazonia chat --session " + session
                      + "`, then run `amazonia turn-queue clear " + session + " --reconciled`")
    return uncertain


def _settled(store, session):
    from .queue_checkpoint import checkpoint as _checkpoint  # the same check enqueue uses
    try:
        return _checkpoint(store, session)
    except (Blocked, KeyError, TypeError, ValueError, OSError):
        raise Blocked("The chat's Egin state is not settled: finish reconciling it with /work before clearing") from None


def clear(home, session, *, reconciled=False, confirm=None):
    """Return the history record. confirm(session, row) -> bool is asked, before the lock,
    for a row whose slice may have had an effect; the locked row must still be that row."""
    session = ident(session)
    store = home.store
    confirmed = None
    row = store.get("turn_queue", session)
    if _refuse(store, session, row, reconciled):
        _settled(store, session)
        if confirm is None or not confirm(session, row):
            raise Blocked("Clearing a row that needed reconciliation requires typed confirmation at a terminal")
        confirmed = digest(row)
    with local_lock(store.root / "queue_locks" / (session + ".lock"), "Queue owner is busy"):
        refuse_unfinished(store, session)
        row = store.get("turn_queue", session)
        uncertain = _refuse(store, session, row, reconciled)
        if uncertain and digest(row) != confirmed:
            raise Blocked("The queue row changed after confirmation; run clear again")
        key = history_key(session, row)
        record = store.get(HISTORY, key)
        if record is None:  # never overwrite: a re-run keeps the first copy
            record = {"session": session, "cleared_at": time.time(), "previous_status": row["status"],
                      "reason": row.get("reason"), "row": row}
            if uncertain:
                record.update(reconciled_by_terminal=True, checkpoint=_settled(store, session))
            store.put(HISTORY, key, record)
        if store.get(HISTORY, key) != record:
            raise Blocked("Queue history copy could not be verified; the row was kept")
        path = store.path("turn_queue", session)
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass
        fsync_dir(path.parent)
        return {"cleared": session, "history": key, **record}


def terminal_confirm(session, row):
    import sys
    if not sys.stdin.isatty():
        return False
    print("The last slice stopped with " + str(row.get("reason")) + ". Confirm you reconciled it with /work.",
          file=sys.stderr)
    return input("Type the session name to clear its queue row: ").strip() == session
