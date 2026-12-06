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

from .storage import Blocked, Store, digest, ident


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
    path = _lock_path(store, session)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink():
        raise Blocked("Unsafe interactive session lock path")
    flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_BINARY", 0)
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    fd = os.open(path, flags, 0o600)
    f = os.fdopen(fd, "r+b", buffering=0)
    locked = False
    try:
        if os.fstat(f.fileno()).st_size == 0:
            f.write(b"\0")
        f.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            locked = True
        except OSError as exc:
            raise Blocked(
                f"Interactive session '{session}' is already running. "
                "Choose a different --session or use --new-session."
            ) from exc
        yield
    finally:
        if locked:
            f.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(f.fileno(), fcntl.LOCK_UN)
        f.close()


def _egin_id(store: Store, session: str) -> str:
    """New sessions are namespaced; legacy direct-ID checkpoints are reused."""
    if store.get("egin_sessions", session) is not None:
        return session
    return "chat-" + digest(["AMAZONIA", "interactive", session])[:40]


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
        else:
            internal = _egin_id(store, session)
            if _claimed_by_another_session(store, internal, session):
                # An unregistered legacy checkpoint may belong to another
                # interactive session. New sessions always get fresh namespaces.
                internal = "chat-" + digest(["AMAZONIA", "interactive", session])[:40]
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
            "checkpoint_status": checkpoint.get("status", "not_started"),
            "project_focus": store.get("session_focus", sid, {}).get("project", ""),
        })
    return sorted(rows, key=lambda r: (r["last_opened_at"] or 0, r["id"]),
                  reverse=True)


def scoped_code_task_id(session: str, task_id: str) -> str:
    """Separate same-named coding tasks from *different* interactive sessions.

    The branch/worktree is reused deliberately only for the same session and
    same logical task ID. This is a trusted proposal-time transformation; the
    resulting task ID is included in the operator's signed approval receipt.
    """
    session, task_id = ident(session), ident(task_id)
    return ("chat-" + task_id[:45] + "-" +
            digest(["chat-code", session, task_id])[:24])
