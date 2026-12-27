"""Operator-installed workspace autonomy for the offline coding worker.

The language model never grants itself autonomy. Only the trusted terminal
installs or removes this record. When present, the coding worker may run more
and longer model-selected experiments in the disposable, network-off Docker
copy, spend more repair rounds, and stops early when it stalls. Cluster
submissions, research data, paid model calls and publication keep their own
approval paths and are unaffected.
"""
from __future__ import annotations

import time
from dataclasses import asdict, dataclass

from .storage import Blocked, Store, digest


@dataclass(frozen=True)
class WorkspaceLimits:
    experiments: int
    experiment_seconds: int
    exploration_max: int
    repairs_max: int
    stall_detection: bool


SUPERVISED = WorkspaceLimits(experiments=8, experiment_seconds=40, exploration_max=300,
                             repairs_max=3, stall_detection=False)
AUTONOMOUS = WorkspaceLimits(experiments=32, experiment_seconds=120, exploration_max=1200,
                             repairs_max=6, stall_detection=True)


def workspace_grant(store: Store) -> dict | None:
    record = store.get("autonomy", "workspace")
    if record is None or record == {"mode": "supervised"}:
        return None
    if (not isinstance(record, dict) or record.get("mode") != "workspace"
            or record.get("limits") != asdict(AUTONOMOUS)
            or record.get("digest") != digest([record.get("mode"), record.get("limits"),
                                               record.get("granted_at")])):
        raise Blocked("Workspace autonomy record is invalid; reinstall it from the terminal")
    return record


def workspace_limits(store: Store) -> tuple[WorkspaceLimits, str | None]:
    grant = workspace_grant(store)
    return (AUTONOMOUS, grant["digest"]) if grant else (SUPERVISED, None)


def set_workspace(store: Store, enabled: bool) -> dict:
    """Terminal-only: install or remove the workspace autonomy grant."""
    if type(enabled) is not bool:
        raise ValueError("enabled must be a boolean")
    if not enabled:
        store.put("autonomy", "workspace", {"mode": "supervised"})
        return {"mode": "supervised", "limits": asdict(SUPERVISED)}
    granted = time.time()
    limits = asdict(AUTONOMOUS)
    record = {"mode": "workspace", "limits": limits, "granted_at": granted,
              "digest": digest(["workspace", limits, granted]),
              "scope": "offline Docker workspace experiments and repairs only"}
    store.put("autonomy", "workspace", record)
    return record


LOCAL_INSPECTION_SCOPE = "read-only inspect_local under registered project roots, deny-list applied"
LOCAL_INSPECTION_DAYS = 30


def _inspection_digest(record):
    return digest(["local_inspection", LOCAL_INSPECTION_SCOPE, record.get("granted_at"),
                   record.get("expires_at"), record.get("session")])


def local_inspection_grant(store: Store, now=None) -> dict | None:
    """The terminal-made grant that lets inspect_local run without a y/N; None when absent or expired.

    The digest detects a damaged or hand-edited record; it is not a signature, so anyone who
    can write the state directory could forge one. The state directory is the trust boundary.
    """
    record = store.get("autonomy", "local_inspection")
    if record is None or record == {"mode": "supervised"}:
        return None
    if (not isinstance(record, dict) or record.get("mode") != "local_inspection"
            or record.get("scope") != LOCAL_INSPECTION_SCOPE
            or not isinstance(record.get("expires_at"), (int, float))
            or record.get("digest") != _inspection_digest(record)):
        raise Blocked("Local inspection grant is invalid; reinstall it from the terminal")
    if (time.time() if now is None else now) >= record["expires_at"]:
        return None
    return record


def set_local_inspection(store: Store, enabled: bool, session: str = "") -> dict:
    """Write or clear a legacy local inspection record. Since F2.2 no product path calls this to
    install one (/mode inspect only explains `amazonia autonomy grant --class read`); existing
    records are honoured until they expire, and tests use it to create one."""
    if type(enabled) is not bool or not isinstance(session, str):
        raise ValueError("enabled must be a boolean and session a string")
    if not enabled:
        store.put("autonomy", "local_inspection", {"mode": "supervised"})
        return {"mode": "supervised"}
    granted = time.time()
    record = {"mode": "local_inspection", "scope": LOCAL_INSPECTION_SCOPE, "granted_at": granted,
              "expires_at": granted + LOCAL_INSPECTION_DAYS * 86_400, "session": session}
    record["digest"] = _inspection_digest(record)
    store.put("autonomy", "local_inspection", record)
    return record


def status(store: Store) -> dict:
    limits, grant = workspace_limits(store)
    return {"mode": "workspace" if grant else "supervised", "grant": grant, "limits": asdict(limits),
            "unchanged": ["cluster submissions", "research data access", "paid model calls",
                          "publication"]}


def failure_fingerprint(receipt: dict) -> str:
    """Identify a failing independent check by its observable output only."""
    return digest([[c.get("argv"), c.get("exit_code"), c.get("error"), c.get("stdout"), c.get("stderr")]
                   for c in receipt.get("checks", [])] + [receipt.get("artifacts")])


def stop_if_stalled(store, key, cursor, receipt, index, rounds):
    """Block an autonomous worker whose independent check failed identically twice."""
    from .task_runtime import advance
    from .telemetry import report_event
    failure = failure_fingerprint(receipt)
    if failure == cursor.get("last_failure"):
        advance(cursor["task"], "blocked", evidence=receipt["evidence"])
        cursor.update(status="stalled")
        store.put("worker_runs", key, cursor)
        report_event(store, "task_transition", key, status="stalled",
                     metrics={"round": index, "remaining": rounds - cursor["used"]})
        raise Blocked("Stalled: the independent check failed identically twice; evidence at "
                      + str(receipt["evidence"]))
    cursor["last_failure"] = failure
