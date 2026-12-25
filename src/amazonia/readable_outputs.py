"""Readable model-facing tool results: ISO 8601 UTC time plus a compact age.

Presentation only. Callers pass stored records; this module returns new values and
never mutates its input, so records, fingerprints and hash inputs stay unchanged.
"""
from __future__ import annotations

import functools
import math
import time
from datetime import datetime, timedelta, timezone

CLOCK = time.time  # Replaceable in tests; read at call time.
SKEW_SECONDS = 5  # A Remote clock a few seconds ahead still reads as "0s ago".
MIN_EPOCH = 946684800  # 2000-01-01T00:00:00Z; smaller numbers are not record times.
LATEST = 10
MAX_METRICS = 16
# Per-event counters that add up across events. Every other metric is a snapshot
# (context_*, *_pct, running totals such as context_compactions): max and latest only.
COUNTERS = frozenset({"model_calls", "tool_calls", "input_tokens", "output_tokens", "total_tokens",
                      "prompt_tokens", "completion_tokens", "cached_tokens", "reasoning_tokens",
                      "wall_seconds"})  # attempts is a running count per campaign: latest/max
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
_TIME_KEYS = {"next_review", "last_review", "expires", "deadline"}
_UNITS = ((86400, "d"), (3600, "h"), (60, "m"), (1, "s"))
_ROW = ("seq", "kind", "subject", "status", "observed_at")


class Raw(dict):
    """Records returned verbatim on explicit request; `readable` leaves them alone."""


def when(value, now=None) -> tuple[str, str] | None:
    """Return (ISO 8601 UTC, compact age) for an epoch time, or None if it is not one."""
    if (isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value)
            or value < MIN_EPOCH):
        return None
    try:
        moment = _EPOCH + timedelta(seconds=value)
    except OverflowError:
        return None
    iso = moment.replace(microsecond=0).isoformat().replace("+00:00", "Z")
    delta = (CLOCK() if now is None else now) - value
    if delta >= -SKEW_SECONDS:
        return iso, _span(max(delta, 0)) + " ago"
    return iso, "in " + _span(-delta)


def _span(seconds: float) -> str:
    for size, unit in _UNITS:
        if seconds >= size or size == 1:
            return f"{int(seconds // size)}{unit}"
    raise AssertionError("unreachable")


def _time_key(key) -> bool:
    return isinstance(key, str) and (key.endswith("_at") or key in _TIME_KEYS)


def readable(value, now=None):
    """Copy JSON-like `value`, showing each numeric time field as ISO plus `<name>_age`."""
    return _walk(value, CLOCK() if now is None else now, [])


def _walk(value, now, hits):
    if isinstance(value, Raw):
        return value
    if isinstance(value, dict):
        result = {}
        for key, item in value.items():
            shown = when(item, now) if _time_key(key) else None
            if shown is None:
                result[key] = _walk(item, now, hits)
                continue
            hits.append(key)
            result[key] = shown[0]
            age = (key[:-3] if key.endswith("_at") else key) + "_age"
            if age not in value:
                result[age] = shown[1]
        return result
    if isinstance(value, (list, tuple)):
        return [_walk(item, now, hits) for item in value]
    return value


def presented(fn):
    """Apply `readable` to a capability's result; the signature and docstring are kept.

    A dict result that shows ages gains a leading `as_of`, so the ages stay
    interpretable when the result is reread later, for example after a resume.
    """
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        result = fn(*args, **kwargs)
        now, hits = CLOCK(), []
        view = _walk(result, now, hits)
        if hits and isinstance(view, dict) and not isinstance(view, Raw) and "as_of" not in view:
            stamp = when(now, now)
            if stamp:
                view = {"as_of": stamp[0], **view}
        return view
    return wrapper


def activity_summary(activity: dict, latest: int = LATEST) -> dict:
    """Bounded view of `telemetry.recent_activity`: the newest events, plus aggregates when truncated."""
    events, warnings = activity["events"], activity["warnings"]
    total, shown = activity["ledger"]["total"], events[:latest]
    result = {}
    if len(events) > len(shown):
        result["shown"] = (f"Showing the newest {len(shown)} of {len(events)} events read ({total} in the "
                           f"ledger); summary covers all {len(events)}. Use key='raw' for full records with "
                           "metrics, hashes and numeric times; limit sets how many (1-30).")
        result["summary"] = _aggregate(events)
    elif events:
        result["shown"] = (f"Showing all {len(events)} events read ({total} in the ledger). "
                           "Use key='raw' for their metrics, hashes and numeric times.")
    else:
        result["shown"] = "No events."
    if shown:
        result["latest"] = [{key: row[key] for key in _ROW} for row in shown]
    if warnings:  # Audit warnings read (limit applies); omitted when there are none.
        result["warnings"] = {"read": len(warnings), "latest": warnings[:3]}
    return {**result, "ledger": activity["ledger"], "privacy": activity["privacy"]}


def _aggregate(events: list) -> dict:
    """Counts by kind and status, subjects, and per-kind metrics (events are newest first)."""
    by_kind, subjects, metrics = {}, {}, {}
    for row in events:
        statuses = by_kind.setdefault(row["kind"], {})
        statuses[row["status"]] = statuses.get(row["status"], 0) + 1
        subjects[row["subject"]] = subjects.get(row["subject"], 0) + 1
        for name, number in row["metrics"].items():
            entry = metrics.setdefault(row["kind"], {}).setdefault(
                name, {"total": 0} if name in COUNTERS else {"latest": number})
            if name in COUNTERS:
                entry["total"] += number
            entry["max"] = max(entry.get("max", number), number)
    omitted = 0
    for kind, names in metrics.items():
        for entry in names.values():
            if "total" in entry:
                entry["total"] = round(entry["total"], 3)
        keep = sorted(names)[:MAX_METRICS]
        omitted += len(names) - len(keep)
        metrics[kind] = {name: names[name] for name in keep}
    repeated = sorted(((count, name) for name, count in subjects.items() if count > 1), reverse=True)
    summary = {"by_kind": {kind: dict(sorted(counts.items())) for kind, counts in sorted(by_kind.items())},
               "subjects": {"distinct": len(subjects), "repeated": {name: count for count, name in repeated[:5]},
                            "repeated_omitted": max(len(repeated) - 5, 0)},
               "metrics": dict(sorted(metrics.items())),
               "span": {"newest_at": events[0]["observed_at"], "oldest_at": events[-1]["observed_at"]}}
    if omitted:
        summary["metrics_omitted"] = omitted
    return summary
