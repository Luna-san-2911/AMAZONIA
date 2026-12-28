"""Small durable records, fail-closed locks, and path safety.

A shared filesystem must be independently verified to provide atomic mkdir,
rename and fsync across compute nodes before concurrent use. No SQLite WAL
database is shared between hosts. Locks are never stolen automatically.
"""
from __future__ import annotations

import contextlib
import contextvars
import hashlib
import json
import os
import re
import tempfile
import time
from pathlib import Path
from typing import Iterator


class Blocked(RuntimeError):
    """An operation cannot safely proceed."""


class PreconditionFailed(Blocked):
    """A read-only check failed before the approved dispatch had any effect.

    Actions honours the no-effect claim only inside the first preflight region of a
    fresh dispatch with no marked effect (effects.py). Anywhere else it is a Blocked.
    """


# The effect ledger of the approved dispatch running in this context, if any.
EFFECT_LEDGER = contextvars.ContextVar("amazonia_effect_ledger", default=None)


class ReadOnlyViolation(RuntimeError):
    """A write, a Remote request or a non-read process inside effects.reads(); never caught as Blocked."""


def mark_effect(kind: str = "effect") -> None:
    """Record a possible effect: a durable write, a subprocess or a Remote request.

    Inside effects.reads() only a hardened read-only git call (kind "git-read", see
    process.run) is allowed and left unmarked; anything else raises ReadOnlyViolation.
    """
    ledger = EFFECT_LEDGER.get()
    if ledger is None:
        return
    if getattr(ledger, "reading", False):
        if kind != "git-read":
            raise ReadOnlyViolation(f"{kind} inside a read-only region")
        return
    ledger.effects += 1


def ident(value: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,95}", value):
        raise ValueError("Invalid identifier")
    return value


def canonical(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                      allow_nan=False).encode("utf-8")


def digest(value: object) -> str:
    return hashlib.sha256(canonical(value)).hexdigest()


def checksum(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def fsync_dir(path: Path) -> None:
    if os.name == "nt":
        return
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def atomic_bytes(path: Path, value: bytes) -> None:
    mark_effect("write")
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, name = tempfile.mkstemp(prefix=".write-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(value)
            f.flush()
            os.fsync(f.fileno())
        os.replace(name, path)
        fsync_dir(path.parent)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def write_json(path: Path, value: object) -> None:
    atomic_bytes(path, canonical(value) + b"\n")


def read_json(path: Path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default
    # Corruption is not treated as a missing state.


def contained(root: Path, target: str | Path) -> Path:
    root = root.resolve(strict=True)
    path = Path(target)
    path = (root / path).resolve() if not path.is_absolute() else path.resolve()
    if path != root and root not in path.parents:
        raise Blocked("Path escapes authorized root")
    return path


@contextlib.contextmanager
def lock(path: Path, *, wait: float = 0) -> Iterator[None]:
    """Exclusive mkdir lock; interrupted owners require explicit reconciliation."""
    path.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + wait
    while True:
        try:
            path.mkdir(mode=0o700)
            break
        except FileExistsError as exc:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise Blocked(f"Busy or unreconciled lock: {path.name}") from exc
            time.sleep(min(0.05, remaining))
    try:
        write_json(path / "owner.json", {"pid": os.getpid(), "time": time.time(),
                        "slurm_job_id": os.environ.get("SLURM_JOB_ID"),
                        "tmux_job_id": os.environ.get("AMAZONIA_EXECUTION_ID")})
        yield
    finally:
        (path / "owner.json").unlink(missing_ok=True)
        path.rmdir()
        fsync_dir(path.parent)


@contextlib.contextmanager
def local_lock(path: Path, busy: str, *, create: bool = True) -> Iterator[None]:
    """A nonblocking local OS lease that disappears with its owning process. Without create,
    a missing lock file raises FileNotFoundError and nothing is created (a probe)."""
    if not create and not path.parent.is_dir():
        raise FileNotFoundError(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        info = path.lstat()
    except FileNotFoundError:
        pass
    else:
        if path.is_symlink() or getattr(info, "st_file_attributes", 0) & 0x400:
            raise Blocked("Unsafe local lock path")
    flags = (os.O_CREAT if create else 0) | os.O_RDWR | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags, 0o600)
    with os.fdopen(fd, "r+b", buffering=0) as handle:
        try:
            if create and os.fstat(handle.fileno()).st_size == 0:
                handle.write(b"\0")
            handle.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise Blocked(busy) from exc
        yield


class Store:
    def __init__(self, root: Path):
        self.root = root.expanduser().resolve()
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)

    def path(self, category: str, key: str) -> Path:
        return self.root / ident(category) / (ident(key) + ".json")

    def get(self, category: str, key: str, default=None):
        return read_json(self.path(category, key), default)

    def put(self, category: str, key: str, value) -> None:
        write_json(self.path(category, key), value)

    def items(self, category: str) -> list[dict]:
        return [read_json(p) for p in sorted((self.root / ident(category)).glob("*.json"))]

    @contextlib.contextmanager
    def transaction(self, name: str = "registry", *, wait: float = 0):
        with lock(self.root / "locks" / ident(name), wait=wait):
            yield

    def legacy_checkpoint_lock(self, session) -> Path:
        """The mkdir lock an older release held on a checkpoint; it is never removed automatically."""
        return self.root / "locks" / ("egin-" + digest(session)[:32])

    @contextlib.contextmanager
    def checkpoint_ownership(self, session, local_session):
        lock_name = "egin-" + digest(session)[:32]
        ownership = (local_lock(self.root / "local_egin_locks" / (lock_name + ".lock"),
                                "This local Egin checkpoint is already in use") if local_session
                     else self.transaction(lock_name))
        with ownership:
            if local_session and self.legacy_checkpoint_lock(session).exists():
                raise Blocked("Legacy Egin lock is unresolved; reconcile before reopening the checkpoint")
            yield
