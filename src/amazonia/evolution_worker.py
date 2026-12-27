"""Evolution worker isolation (R38 P5.7); the worker entry point is ``evolution.worker_main``.

The Home keeps the store. The worker gets a fresh private directory that holds
only its lease; it claims the lease there once, runs ShinkaEvolve and writes one
result file. The Home validates that file (schema, size) and imports it under
the run record and budget reservation it already holds. The worker's argv and
environment name no store path (HOME, TMP and XDG directories point into the
private directory); the approved model key, if any, is in the worker's
environment and is not inherited by candidate evaluation (``evolution_eval``).

None of this is a write boundary: a process running as the Home user can still
open the store by its real path. Real isolation requires the operator wrapper to
run the worker as a separate user or in a container, which the operator declares
in AMAZONIA_EVOLUTION_ISOLATION (see ``isolation_mode``).
"""
from __future__ import annotations

import json
import os
import shutil
import stat
import tempfile
import time
from pathlib import Path

from .storage import Blocked, canonical, digest, write_json

LEASE, CLAIM, RESULT = "lease.json", "claim.json", "result.json"
MAX_LEASE, MAX_CLAIM, MAX_RESULT = 16_384, 4_096, 65_536
COMPLETE = "candidate_evaluation_complete"
PROMOTION = "requires independent holdout validation and review"
LEASE_KEYS = ("run_id", "policy", "policy_digest", "worker_model", "seed_sha256",
              "evaluator_sha256", "gate_receipt_sha256", "task_root",
              "reserved_usd", "reserved_evaluations")


ISOLATION_ENV = "AMAZONIA_EVOLUTION_ISOLATION"
ISOLATED_MODES = ("separate_uid", "container")
SAME_UID_RISK = "accept_same_uid_risk"
PASSED_ENV = ("PATH", "SYSTEMROOT", "WINDIR", "LANG", "LC_ALL")
REDIRECTED = {"HOME": "home", "USERPROFILE": "home", "APPDATA": "home/appdata",
              "LOCALAPPDATA": "home/localappdata", "XDG_CONFIG_HOME": "home/.config",
              "XDG_DATA_HOME": "home/.local/share", "XDG_STATE_HOME": "home/.local/state",
              "XDG_CACHE_HOME": "home/.cache", "XDG_RUNTIME_DIR": "runtime",
              "TMP": "tmp", "TEMP": "tmp", "TMPDIR": "tmp"}


TERMINAL_RUN = "candidates_unverified"


def run_unsettled(store, policy_id: str) -> bool:
    """Any run that is not terminal (including a previous release's worker_running)."""
    return any(x.get("policy") == policy_id and x.get("status") != TERMINAL_RUN
               for x in store.items("evolution_runs"))


def isolation_mode() -> str:
    """The operator's declared write boundary for the wrapper; refuse launch without one."""
    mode = os.environ.get(ISOLATION_ENV, "").strip()
    if mode not in (*ISOLATED_MODES, SAME_UID_RISK):
        raise Blocked("Set " + ISOLATION_ENV + " to separate_uid or container for the evolution "
                      "wrapper (or " + SAME_UID_RISK + " to run candidates as the Home user, "
                      "who can write the Home store)")
    return mode


def worker_environment(work: Path, credentials: dict, environ=None) -> dict:
    """PATH-like basics, home/temp/XDG directories inside the work dir, and the model key."""
    environ = os.environ if environ is None else environ
    env = {k: v for k, v in environ.items() if k.upper() in PASSED_ENV}
    for key, sub in REDIRECTED.items():
        path = Path(work) / sub
        path.mkdir(parents=True, exist_ok=True, mode=0o700)
        env[key] = str(path)
    env.update(credentials)
    return env


def results_path(task_root) -> str:
    return str(Path(task_root) / "results")


def prepare(store, lease: dict) -> Path:
    """Create the worker's private directory outside the store and write its lease."""
    if set(lease) != set(LEASE_KEYS):
        raise ValueError("Incomplete evolution lease")
    work = Path(tempfile.mkdtemp(prefix="amazonia-evolve-")).resolve()
    store_root = Path(store.root).resolve()
    if work == store_root or store_root in work.parents or work in store_root.parents:
        shutil.rmtree(work, ignore_errors=True)
        raise Blocked("Evolution worker directory must be outside the Home store")
    write_json(work / LEASE, lease)
    return work


def read_small(path: Path, limit: int):
    """Open without following links, fstat the descriptor, then read at most limit+1 bytes."""
    bad = "Evolution worker file " + Path(path).name + " is not a small regular file"
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return None
    if getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400):
        raise Blocked(bad)
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    try:
        fd = os.open(path, flags)
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise Blocked(bad) from exc
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
        os.close(fd)  # fdopen refuses a directory on POSIX; check first
        raise Blocked(bad)
    with os.fdopen(fd, "rb") as f:
        data = f.read(limit + 1)
    if len(data) > limit:
        raise Blocked(bad)
    try:
        return json.loads(data.decode("utf-8"))
    except ValueError as exc:
        raise Blocked("Evolution worker file " + Path(path).name + " is malformed") from exc


CONTAINER_MARKERS = ("/.dockerenv", "/run/.containerenv")


def isolation_facts() -> dict:
    """What the worker can see of its own boundary; reported in the claim, not proof."""
    getuid = getattr(os, "getuid", None)
    return {"uid": getuid() if getuid else None,
            "container_marker": any(os.path.exists(m) for m in CONTAINER_MARKERS)}


def isolation_check(work: Path, declared: str, home_uid=None) -> str:
    """Compare the claim's facts with the operator's declaration.

    passed / not_applicable (same-uid risk accepted) / failed / unknown (no uid on
    Windows). This is a basic check of an attestation, not a proof of isolation.
    """
    if declared == SAME_UID_RISK:
        return "not_applicable"
    try:
        record = read_small(Path(work) / CLAIM, MAX_CLAIM)
    except Blocked:
        return "failed"
    if not isinstance(record, dict):
        return "failed"
    uid, marker = record.get("uid"), record.get("container_marker")
    if (uid is not None and type(uid) is not int) or type(marker) is not bool:
        return "failed"
    if declared == "container":
        return "passed" if marker else "failed"
    if home_uid is None:
        home_uid = os.getuid() if hasattr(os, "getuid") else None
    if uid is None or home_uid is None:
        return "unknown"
    return "passed" if uid != home_uid else "failed"


def settled_status(check: str) -> str:
    """Never report success on an unproven isolation claim."""
    return TERMINAL_RUN if check in ("passed", "not_applicable") else "isolation_unverified"


def claim(work: Path) -> dict:
    """Claim the single-use lease before the first API call; a repeat is refused."""
    lease = read_small(Path(work) / LEASE, MAX_LEASE)
    if not isinstance(lease, dict) or set(lease) != set(LEASE_KEYS):
        raise Blocked("Evolution worker lease is missing or malformed")
    body = canonical({"run_id": lease["run_id"], "lease_sha256": digest(lease),
                      "claimed_at": time.time(), **isolation_facts()})
    try:
        fd = os.open(Path(work) / CLAIM, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        raise Blocked("Evolution worker lease already claimed; this run ID cannot run again") from None
    with os.fdopen(fd, "wb") as f:
        f.write(body)
        f.flush()
        os.fsync(f.fileno())
    return lease


def collect(work: Path, lease: dict) -> tuple[float | None, dict | None, str]:
    """Read the claim and the result; return (claimed_at, receipt, error)."""
    try:
        record = read_small(Path(work) / CLAIM, MAX_CLAIM)
        if record is not None and (
                not isinstance(record, dict) or record.get("run_id") != lease["run_id"]
                or record.get("lease_sha256") != digest(lease)
                or type(record.get("claimed_at")) is not float):
            raise Blocked("Evolution worker claim does not match its lease")
    except Blocked as exc:
        # Uncertain: the worker may have spent; the caller records it for reconciliation.
        return time.time(), None, str(exc)
    claimed_at = record["claimed_at"] if record is not None else None
    try:
        result = read_small(Path(work) / RESULT, MAX_RESULT)
    except Blocked as exc:
        return claimed_at, None, str(exc)
    if claimed_at is None:
        return None, None, "Evolution worker did not confirm the certified one-time execution lease"
    expected = {"run_id": lease["run_id"], "results": results_path(lease["task_root"]),
                "status": COMPLETE, "promotion": PROMOTION}
    if result is None:
        return claimed_at, None, "Missing experiment completion receipt"
    if result != expected:
        return claimed_at, None, "Malformed experiment completion receipt"
    return claimed_at, {k: expected[k] for k in ("results", "status", "promotion")}, ""


def discard(work: Path) -> None:
    shutil.rmtree(work, ignore_errors=True)
