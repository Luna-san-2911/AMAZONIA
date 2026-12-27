"""Judging a chat again on an archive re-run (session_archive): idle checks, earlier rounds."""
from __future__ import annotations

from .archive_text import FORCED, REASONS, WARNINGS
from .home_migration import ARCHIVABLE
from .session_status import ARCHIVE, CURRENT_IN_FLIGHT, in_flight_details, migration_status
from .storage import Blocked, ident

NAMED = ARCHIVABLE | CURRENT_IN_FLIGHT  # archived without --force when the chat is named


def idle(store, session, checkpoint):
    """A forced archive takes only an idle chat: no step in flight, no open turn (the session
    lock, held by _locked, already refuses an open terminal)."""
    state = store.get("egin_sessions", checkpoint) or {}
    if state.get("inflight") or state.get("status") == "running":
        raise Blocked(f"Session {session} has an open or interrupted turn; finish it with /resume before "
                      "archiving it with --force")


def refresh(store, entry, row, known):
    """A re-run of an unfinished entry judges the chat again under the locks: it may have run
    meanwhile (no marker stopped it). Its status, warning and in-flight details are updated, and
    an entry that is forced now must find the chat idle."""
    if entry.get("archived_at") and store.path("interactive_sessions", entry["session"]).exists():
        found = migration_status(store, row["model"], entry["egin_checkpoint"], known)
        if found not in ("archive_pending", "restore_pending") and found != entry["migration"]:
            forced = found not in NAMED
            if forced:
                idle(store, entry["session"], entry["egin_checkpoint"])
            entry.update(migration=found, forced=forced,
                         reason=FORCED.format(found) if forced else REASONS[found])
            entry.pop("warning", None)
            entry.pop("in_flight", None)
            entry["current"] = found in CURRENT_IN_FLIGHT
            if found in WARNINGS:
                entry["warning"] = WARNINGS[found]
                entry["in_flight"] = in_flight_details(store, entry["egin_checkpoint"],
                                                       store.get("egin_sessions", entry["egin_checkpoint"]) or {})
            store.put(ARCHIVE, entry["archive_id"], entry)
        elif entry.get("forced"):
            idle(store, entry["session"], entry["egin_checkpoint"])
    return entry


def earlier(store, found, entry):
    """The marker is a settled earlier round of this checkpoint (restored, or complete)."""
    if found.get("state") not in ("restored", "complete"):
        return False
    other = store.get(ARCHIVE, ident(found.get("archive_id") or "missing"))
    return (isinstance(other, dict) and other.get("egin_checkpoint") == entry["egin_checkpoint"]
            and isinstance(other.get("round"), int) and other["round"] < entry["round"])
