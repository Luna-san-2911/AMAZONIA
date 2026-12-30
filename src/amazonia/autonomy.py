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
from .tool_errors import ArgumentError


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
            "continuation": shown(store),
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


# Automatic continuation (R40 P4): the default limits of `amazonia autonomy continue`. They live
# here, beside the other terminal-installed records, and are written only by this module's CLI path.
LIMITS = "continuation_limits"
SLICES_MAX, HOURS_MIN, HOURS_MAX = 50, 0.1, 24
DEFAULT_DAYS, MAX_DAYS = 30, 90
ALL = "all"


@dataclass(frozen=True)
class ContinuationLimits:
    slices: int
    hours: float

    def __post_init__(self):
        if type(self.slices) is not int or not 1 <= self.slices <= SLICES_MAX:
            raise ArgumentError("slices", f"Use 1-{SLICES_MAX} continuation slices")
        if (isinstance(self.hours, bool) or not isinstance(self.hours, (int, float))
                or not HOURS_MIN <= self.hours <= HOURS_MAX):
            raise ArgumentError("hours", f"Use {HOURS_MIN}-{HOURS_MAX} hours for continuation")


def _digest(record):
    return digest(["continue", record.get("slices"), record.get("hours"), record.get("session"),
                   record.get("granted_at"), record.get("expires_at")])


def set_default(store, limits, *, session="", all_sessions=False, days=DEFAULT_DAYS, now=None):
    """Terminal-only: store the default continuation limits for one session or every session."""
    if bool(session) == bool(all_sessions):
        raise ArgumentError("limits", "Give exactly one of --session <id> or --all-sessions")
    if type(days) is not int or not 1 <= days <= MAX_DAYS:
        raise ArgumentError("limits", f"--days must be a whole number from 1 to {MAX_DAYS}")
    if not isinstance(limits, ContinuationLimits):
        raise ArgumentError("limits", "limits must be ContinuationLimits")
    granted = time.time() if now is None else now
    record = {"mode": "continue", "slices": limits.slices, "hours": limits.hours,
              "session": ALL if all_sessions else session, "granted_at": granted,
              "expires_at": granted + days * 86_400}
    record["digest"] = _digest(record)
    store.put(LIMITS, record["session"], record)
    return record


def revoke_default(store, *, session="", all_sessions=False):
    if bool(session) == bool(all_sessions):
        raise ArgumentError("limits", "Give exactly one of --session <id> or --all-sessions")
    key = ALL if all_sessions else session
    had = store.get(LIMITS, key) is not None
    store.put(LIMITS, key, {"mode": "revoked", "session": key})
    return {"revoked": [key] if had else []}


def _current(record, now):
    try:
        return (isinstance(record, dict) and record.get("mode") == "continue"
                and record.get("digest") == _digest(record) and now < record["expires_at"]
                and ContinuationLimits(record["slices"], record["hours"]) is not None)
    except (KeyError, TypeError, ValueError):
        return False


def default_limits(store, session, now=None):
    """The unexpired terminal-set limits for this session (its own, else the all-sessions one), or None."""
    moment = time.time() if now is None else now
    for key in (session, ALL):
        record = store.get(LIMITS, key) if key else None
        if _current(record, moment):
            return ContinuationLimits(record["slices"], record["hours"])
    return None


def shown(store, now=None):
    """The current default limits, for `amazonia autonomy` status."""
    moment = time.time() if now is None else now
    return [{"session": r["session"], "slices": r["slices"], "hours": r["hours"],
             "expires_at": r["expires_at"], "digest": r["digest"]}
            for r in store.items(LIMITS) if _current(r, moment)]


def continue_cli(args, store):
    """`amazonia autonomy continue --slices N --hours H [--session S | --all-sessions] [--revoke]`."""
    import json
    try:
        if args.revoke:
            changed = revoke_default(store, session=args.session or "", all_sessions=args.all_sessions)
        elif args.slices is None or args.hours is None:
            raise ArgumentError('limits', "Give --slices and --hours, or --revoke")
        else:
            changed = set_default(store, ContinuationLimits(args.slices, args.hours),
                                  session=args.session or "", all_sessions=args.all_sessions, days=args.days)
    except ValueError as exc:
        print("Refused: " + str(exc))
        return 2
    print(json.dumps({**status(store), "changed": changed}, indent=2))
    return 0
