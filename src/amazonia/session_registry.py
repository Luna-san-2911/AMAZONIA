"""Independent Home conversations with durable, process-exclusive Egin ownership.

Interactive sessions have no artificial count limit. Only autonomous research
projects consume the separate five-owner HPC quota. Local OS file locks protect
one conversational checkpoint for the *whole* terminal lifetime, including
human approval prompts, without locking other conversations or Git projects.

Uses standard-library flock on POSIX and msvcrt.locking on Windows. Locks are
released by the OS if the terminal process crashes; metadata is advisory,
while the lock determines whether a session is currently active.
"""
from __future__ import annotations

import contextlib
import os
import secrets
import time
from pathlib import Path
from typing import Iterator

from .storage import Blocked, Store, digest, ident, local_lock


def new_session_id() -> str:
    """Generate a short independent ID for another Zed/terminal conversation."""
    return "s-" + secrets.token_hex(8)


def _lock_path(store: Store, session: str) -> Path:
    return store.root / "interactive_locks" / (
        "chat-" + digest(["interactive", ident(session)])[:40] + ".lock"
    )


@contextlib.contextmanager
def _exclusive_session(store: Store, session: str) -> Iterator[None]:
    """Nonblocking exclusive lock, scoped to one session, not to all of Home."""
    busy = (f"Interactive session '{session}' is already running. "
            "Choose a different --session or use --new-session.")
    with local_lock(_lock_path(store, session), busy):
        yield


# Archived Home chats (session_archive): an entry per archive round, and a marker per old
# checkpoint ID. The checkpoint's own records stay in place under that ID.
ARCHIVE = "archived_sessions"
ARCHIVE_MARKERS = "archived_checkpoints"
CHECKPOINT_RECORDS = ("egin_sessions", "egin_effect_intents", "egin_step_log")


def marker(store: Store, checkpoint: str):
    """The archive marker of a checkpoint ID, in any state, or None."""
    found = store.get(ARCHIVE_MARKERS, ident(checkpoint))
    return found if isinstance(found, dict) else None


def unfinished(store: Store, session: str):
    """The marker of this chat's archive or restore when it did not finish, else None."""
    current = store.get("interactive_sessions", ident(session))
    internal = current.get("egin_id") if isinstance(current, dict) else None
    found = marker(store, internal) if isinstance(internal, str) else None
    return found if found and found.get("state") in ("pending", "restoring") else None


def refuse_unfinished(store: Store, session: str, *, required: bool = False) -> None:
    """Blocked while an archive or restore of this chat is unfinished: nothing may change it.
    With required, also when the chat has no interactive record (it was archived meanwhile)."""
    if required and store.get("interactive_sessions", ident(session)) is None:
        raise Blocked("Unknown conversation")
    found = unfinished(store, session)
    if found and found["state"] == "pending":
        raise Blocked(f"The archive of session {session} did not finish; finish it with amazonia sessions "
                      f"--archive {session} --yes")
    if found:
        raise Blocked(f"The restore of session {session} did not finish; run amazonia sessions --restore "
                      f"{found['archive_id']} --yes again")


def inbox_lock(store: Store, session: str):
    """The Hub steering inbox lock of one chat (hub.queue_steering, take_steering, the archive)."""
    return local_lock(store.root / "hub_inbox_locks" / (ident(session) + ".lock"),
                      "The conversation inbox is busy")


def archived_checkpoint(store: Store, session: str):
    """The old checkpoint ID of the most recently archived chat with this name, or None."""
    rows = [row for row in store.items(ARCHIVE) if isinstance(row, dict) and row.get("session") == session
            and row.get("state") in ("pending", "complete")]
    rows.sort(key=lambda row: row.get("archived_at") or 0)
    return rows[-1].get("egin_checkpoint") if rows else None


def _archived(store: Store, session: str) -> list:
    """This name's archive entries whose chat is archived now (not restored), oldest first."""
    current = store.get("interactive_sessions", ident(session))
    own = current.get("egin_id") if isinstance(current, dict) else None
    # The live chat's own entry (an archive or restore of it in progress) is not its predecessor.
    rows = [row for row in store.items(ARCHIVE) if isinstance(row, dict) and row.get("session") == session
            and row.get("state") in ("pending", "restoring", "complete") and row.get("egin_checkpoint") != own]
    return sorted(rows, key=lambda row: (row.get("archived_at") or 0, row.get("round") or 0))


def _number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def predecessor_proposals(store: Store, session: str, *, exclude: str = "") -> dict:
    """{proposal ID: archive ID} for the proposals under this name that belong to an archived chat.

    An archive entry links every proposal under the name that it found under the locks (exact,
    no clocks). A proposal no entry links that was created before the current chat's record
    belongs to the latest archived chat too: that catches one written after the archive and
    before the new chat. A missing or non-numeric time is ambiguous and counts as archived, and
    so does a clock that stepped back; the cost of a wrong tag is an explicit `approve <id>` and
    no model follow-up, the cost of a missed one is a fresh model told it proposed it.
    """
    entries = [row for row in _archived(store, ident(session)) if row.get("archive_id") != exclude]
    if not entries:
        return {}
    found = {key: entry["archive_id"] for entry in entries for key in entry.get("proposals") or []}
    current = store.get("interactive_sessions", ident(session))
    created = current.get("created_at") if isinstance(current, dict) else None
    for row in store.items("proposals"):
        if not isinstance(row, dict) or row.get("session") != session or row.get("id") in found:
            continue
        when = row.get("created_at")
        if not (_number(created) and _number(when) and when > created):
            found[row.get("id")] = entries[-1]["archive_id"]
    return found


def tag_proposals(store: Store, session: str, rows: list) -> list:
    """The rows, each from an archived chat carrying `archived_chat` (its archive ID)."""
    tags = predecessor_proposals(store, session) if rows else {}
    return [{**row, "archived_chat": tags[row.get("id")]} if row.get("id") in tags else row for row in rows]


def uncertain_predecessors(store: Store, session: str) -> list:
    """Archive IDs of archived chats under this name whose last step may have had an effect."""
    return [row["archive_id"] for row in _archived(store, ident(session))
            if row.get("migration") in ("in_flight_uncertain", "in_flight_uncertain_current")]


def _used(store: Store, internal: str) -> bool:
    return marker(store, internal) is not None or any(
        store.path(category, internal).exists() for category in CHECKPOINT_RECORDS)


def _fresh(store: Store, session: str) -> str:
    """The namespaced ID, or a new one when that ID belongs to an archived chat (its records stay
    under it), so the old and the new chat's receipts, intents and step logs never mix."""
    internal = "chat-" + digest(["AMAZONIA", "interactive", session])[:40]
    for number in range(1, 101):
        if not _used(store, internal):
            return internal
        internal = "chat-" + digest(["AMAZONIA", "interactive", session, number])[:40]
    raise Blocked("Too many archived chats under this name; start this chat under another --session name, "
                  "or restore an archived one (amazonia sessions --archived)")


def _egin_id(store: Store, session: str) -> str:
    """New sessions are namespaced; legacy direct-ID checkpoints are reused unless archived."""
    if store.get("egin_sessions", session) is not None and marker(store, session) is None:
        return session
    return _fresh(store, session)


def _claimed_by_another_session(store: Store, internal: str, session: str) -> bool:
    """Reject metadata aliases; process locks alone cannot protect alias IDs."""
    return any(row.get("session") != session and row.get("egin_id") == internal
               for row in store.items("interactive_sessions"))


@contextlib.contextmanager
def open_interactive(store: Store, session: str, model: str) -> Iterator[str]:
    """Register and exclusively own a chat until its CLI returns or crashes.

    The stored Egin ID does not change across restarts, but different
    interactive session IDs can never accidentally share an Egin checkpoint.
    """
    session = ident(session)
    if not isinstance(model, str) or not model:
        raise ValueError("A configured model is required")
    with _exclusive_session(store, session):
        current = store.get("interactive_sessions", session)
        if current:
            if current["model"] != model or current["session"] != session:
                raise Blocked(
                    "This interactive Egin checkpoint is bound to another model; "
                    "start a new session instead of changing its model."
                )
            if not isinstance(current.get("egin_id"), str):
                raise Blocked("Invalid interactive session checkpoint binding")
            internal = ident(current["egin_id"])
            refuse_unfinished(store, session)
        else:
            internal = _egin_id(store, session)
            if _claimed_by_another_session(store, internal, session):
                # An unregistered legacy checkpoint may belong to another
                # interactive session. New sessions always get fresh namespaces.
                internal = _fresh(store, session)
            current = {"session": session, "egin_id": internal, "model": model,
                       "created_at": time.time(), "opens": 0}
        if _claimed_by_another_session(store, internal, session):
            raise Blocked("Interactive sessions cannot share an Egin checkpoint")
        # All metadata writes are atomic and this particular session is
        # already exclusively locked. There is no shared global session lock.
        current["opens"] += 1
        current["status"] = "open"
        current["last_opened_at"] = time.time()
        current["local_pid"] = os.getpid()
        store.put("interactive_sessions", session, current)
        try:
            yield internal
        finally:
            record = store.get("interactive_sessions", session, current)
            record.update(status="idle", last_closed_at=time.time(), local_pid=None)
            store.put("interactive_sessions", session, record)


def is_active(store: Store, session: str) -> bool:
    """Query a local OS lock, never infer liveness from old metadata."""
    session = ident(session)
    try:
        with _exclusive_session(store, session):
            return False
    except Blocked:
        return True


def list_sessions(store: Store, session: str = "") -> list[dict]:
    """List local conversations without any model calls or remote SSH access."""
    if session:
        ident(session)
    rows = []
    for record in store.items("interactive_sessions"):
        if session and record["session"] != session:
            continue
        sid = ident(record["session"])
        internal = ident(record["egin_id"])
        checkpoint = store.get("egin_sessions", internal, {})
        rows.append({
            "id": sid, "model": record["model"], "egin_checkpoint": internal,
            "active": is_active(store, sid),
            "last_opened_at": record.get("last_opened_at"),
            "last_closed_at": record.get("last_closed_at"),
            "opens": record.get("opens", 0),
            "task_phase": checkpoint.get("task", {}).get("phase"),
            "checkpoint_status": checkpoint.get("status", "not_started"),
            "project_focus": store.get("session_focus", sid, {}).get("project", ""),
        })
    return sorted(rows, key=lambda r: (r["last_opened_at"] or 0, r["id"]),
                  reverse=True)


def code_task_scope(store: Store, session: str) -> str:
    """The empty scope (the name's original one) unless an archived chat used this name before the current
    chat: then the current chat's checkpoint ID, so its coding worktrees and worker runs never
    meet an archived chat's. The first chat under the name (also once restored) keeps the empty scope, so
    the derived task ID is byte-identical for every name that was never archived."""
    rows = sorted((row for row in store.items(ARCHIVE) if isinstance(row, dict) and row.get("session") == session),
                  key=lambda row: (row.get("archived_at") or 0, row.get("round") or 0))
    if not rows:
        return ""
    current = (store.get("interactive_sessions", ident(session)) or {}).get("egin_id")
    if current == rows[0].get("egin_checkpoint"):
        return ""
    if not isinstance(current, str) or not current:
        raise Blocked("This name has archived chats and no current chat; propose coding work from an open chat")
    return current


def scoped_code_task_id(session: str, task_id: str, scope: str = "") -> str:
    """Separate same-named coding tasks from *different* interactive sessions.

    The branch/worktree is reused deliberately only for the same session and
    same logical task ID. This is a trusted proposal-time transformation; the
    resulting task ID is included in the operator's signed approval receipt.
    """
    session, task_id = ident(session), ident(task_id)
    if len(task_id) > 45:
        # The scoped ID keeps 45 characters; a longer label could not be proposed again to continue.
        from .tool_errors import ArgumentError
        raise ArgumentError("task_id", "task_id must be at most 45 characters, so the same label can "
                            "continue this work later.")
    return ("chat-" + task_id[:45] + "-" +
            digest(["chat-code", session, task_id, *([ident(scope)] if scope else [])])[:24])
