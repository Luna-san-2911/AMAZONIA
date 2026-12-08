"""Small durable records, fail-closed locks, and path safety.

A shared filesystem must be independently verified to provide atomic mkdir,
rename and fsync across compute nodes before concurrent use. No SQLite WAL
database is shared between hosts. Locks are never stolen automatically.
"""
from __future__ import annotations

import contextlib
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
def lock(path: Path) -> Iterator[None]:
    """Exclusive mkdir lock; interrupted owners require explicit reconciliation."""
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        path.mkdir(mode=0o700)
    except FileExistsError as exc:
        raise Blocked(f"Busy or unreconciled lock: {path.name}") from exc
    try:
        write_json(path / "owner.json", {"pid": os.getpid(), "time": time.time(),
                        "slurm_job_id": os.environ.get("SLURM_JOB_ID"),
                        "tmux_job_id": os.environ.get("AMAZONIA_EXECUTION_ID")})
        yield
    finally:
        (path / "owner.json").unlink(missing_ok=True)
        path.rmdir()
        fsync_dir(path.parent)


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
    def transaction(self, name: str = "registry"):
        with lock(self.root / "locks" / ident(name)):
            yield
