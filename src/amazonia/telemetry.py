"""Privacy-minimized, tamper-evident local operation ledger.

A source for future Agent Lake/Engine export; it is not a native connected
service, not an instruction channel, and never stores raw prompts or reads.
"""
from __future__ import annotations
import math
import time
from pathlib import Path
from .storage import Blocked, Store, atomic_bytes, canonical, digest, ident

# Evolution remains allowed so historical ledgers can be read and verified.
ALLOWED = {"campaign_state", "action_outcome", "code_task", "evolution",
           "host_status", "memory_sync", "scientific_qc", "research_search",
           "egin_turn", "code_preflight", "task_transition", "recovery",
           "step_log"}


def append_event(store: Store, kind: str, subject: str, *, status: str,
                 metrics: dict | None = None) -> dict:
    if kind not in ALLOWED:
        raise ValueError("Unknown event kind")
    ident(subject)
    if len(status) > 128:
        raise ValueError("Status too long")
    cleaned = {}
    for name, value in (metrics or {}).items():
        ident(name)
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            raise ValueError("Only numeric metrics are permitted")
        if not math.isfinite(value):
            raise ValueError("Nonfinite metric")
        cleaned[name] = value
    with store.transaction("telemetry"):
        head = store.get("telemetry", "head", {"seq": 0, "hash": "0" * 64})
        number = head["seq"] + 1
        if store.get("telemetry_events", f"{number:012d}") is not None:
            raise Blocked("Unreconciled telemetry event blocks new writes")
        body = {"seq": number, "kind": kind, "subject": subject,
                "status": status, "metrics": cleaned,
                "observed_at": time.time(), "prev_hash": head["hash"]}
        record = {**body, "hash": digest(body)}
        # Write event before advancing head; an interrupted write creates
        # a detectable pending event requiring reconciliation.
        store.put("telemetry_events", f"{number:012d}", record)
        store.put("telemetry", "head", {"seq": number, "hash": record["hash"]})
        return record


def verify_chain(store: Store) -> dict:
    head = store.get("telemetry", "head", {"seq": 0, "hash": "0" * 64})
    previous = "0" * 64
    for number in range(1, head["seq"] + 1):
        rec = store.get("telemetry_events", f"{number:012d}")
        if not rec:
            raise Blocked(f"Telemetry event {number} missing")
        body = {k: v for k, v in rec.items() if k != "hash"}
        if rec["seq"] != number or rec["prev_hash"] != previous or digest(body) != rec["hash"]:
            raise Blocked(f"Telemetry event {number} is corrupt or changed")
        previous = rec["hash"]
    if previous != head["hash"]:
        raise Blocked("Telemetry ledger head mismatch")
    extra = store.get("telemetry_events", f"{head['seq'] + 1:012d}")
    if extra:
        raise Blocked("Unreconciled telemetry write exists beyond head")
    return {"verified": True, "events": head["seq"], "head_sha256": previous}


def export_events(store: Store, output: Path, *, max_events: int = 10000):
    # No automatic network transmission. Explicit user-authorized local file.
    head = verify_chain(store)
    if head["events"] > max_events:
        raise Blocked("Ledger exceeds approved bounded export")
    lines = [canonical(store.get("telemetry_events", f"{i:012d}"))
             for i in range(1, head["events"] + 1)]
    atomic_bytes(output, b"\n".join(lines) + (b"\n" if lines else b""))
    return {"file": str(output), "events": head["events"],
            "head_sha256": head["head_sha256"],
            "privacy": "No raw prompts, logs, secrets or biological data"}



def report_event(store: Store, kind: str, subject: str, *, status: str,
                 metrics: dict | None = None) -> dict | None:
    """Append best-effort diagnostics *after* the authoritative state write.

    Never turn a successfully committed external action into an apparent
    failure because the secondary event stream is broken. Record a separate
    explicit warning for later reconciliation, without storing private text.
    """
    try:
        append_event(store, kind, subject, status=status, metrics=metrics)
        return None
    except (Blocked, OSError, ValueError) as exc:
        warning = {"kind": kind, "subject": subject, "event": status,
                   "status": "audit_unavailable", "error_type": type(exc).__name__,
                   "observed_at": time.time()}
        key = "w-" + digest([kind, subject, status, warning["observed_at"]])[:40]
        try:
            store.put("telemetry_warnings", key, warning)
        except OSError:
            warning["warning_persistence"] = "also_failed"
        return warning



def recent_activity(store: Store, *, limit: int = 30, kind: str | None = None) -> dict:
    """Bounded agent/runtime debugging without leaking source text or prompts."""
    if type(limit) is not int or not 1 <= limit <= 100:
        raise ValueError("Review at most one hundred events")
    if kind is not None and kind not in ALLOWED:
        raise ValueError("Unsupported event filter")
    ledger = verify_chain(store)
    result = []
    for seq in range(ledger["events"], 0, -1):
        row = store.get("telemetry_events", f"{seq:012d}")
        if kind is not None and row["kind"] != kind:
            continue
        result.append({key: row[key] for key in
                       ("seq", "kind", "subject", "status", "metrics",
                        "observed_at", "hash")})
        if len(result) >= limit:
            break
    warnings = sorted(store.items("telemetry_warnings"),
                      key=lambda row: row["observed_at"], reverse=True)[:limit]
    return {"events": result, "warnings": warnings,
            "ledger": {"verified": ledger["verified"],
                       "head_sha256": ledger["head_sha256"],
                       "total": ledger["events"]},
            "privacy": "No prompts, raw logs, credentials or biological data"}
