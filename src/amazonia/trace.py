"""Read-only `amazonia trace <session>`: per-step native telemetry, or what a checkpoint still shows.

It never writes, takes no lock and prints no message content, tool arguments or outputs,
provider error text or paths: only step numbers, times, counters, tool names from a closed
set, error codes from a closed set, the number of calls whose stray arguments a tool
without parameters ignored, and whether a final reply followed a failed last execution.
"""
from __future__ import annotations

import datetime
import json
from collections import Counter
from pathlib import Path

from .step_log import (COUNTERS, NAMESPACE, clean_code, clean_reason, clean_status, clean_tool, native_context,
                       safe_name, tool_activity)
from .session_registry import archived_checkpoint
from .storage import Blocked, Store, ident

TOKENS = ("prompt_tokens", "cached_tokens", "completion_tokens", "reasoning_tokens")
NATIVE = ("elided", "summarised", "model_timeouts", "model_stalls")
CONTEXT = ("compacted", "messages_before", "messages_after", "bytes_before", "bytes_after", "omitted_observations",
           "reasoning_stripped", "reasoning_bytes_removed", "bytes_stripped", "exchanges_dropped", "tier1_clears")
RECONSTRUCTED = "reconstructed from checkpoint: Egin model-call and tool times only, no step wall times"
OUTAGE = ("during a 429 or 5xx outage Egin keeps retrying for up to 600 s: a step whose deadline is shorter "
          "ends as process_timeout with no status, otherwise as native_error with the final status")
UNAVAILABLE = {
    "http_retries_inside_a_step": "n/a: Egin retries 429 and 5xx inside one model call for up to 600 s and "
                                  "reports no count; only the final status of a call it gave up on is logged",
}
UNAVAILABLE_RECONSTRUCTED = {
    **UNAVAILABLE,
    "step_wall_time": "n/a: the checkpoint keeps Egin's per-call model time (ms) and event times (at), "
                      "not AMAZONIA step durations",
    "stopped_or_failed_steps": "n/a: a stopped or failed step leaves no record in the checkpoint",
    "context_per_step": "n/a: the checkpoint keeps only the AMAZONIA compaction total",
    "system_message_changes": "n/a: the checkpoint keeps only the current system message",
    "final_http_status": "n/a: a failed model call leaves no record in the checkpoint",
}


def _number(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _iso(seconds):
    if not seconds:
        return None
    try:
        return datetime.datetime.fromtimestamp(seconds).astimezone().isoformat(timespec="seconds")
    except (OverflowError, OSError, ValueError):
        return None


def _list(values, clean):
    return [clean(v) for v in values] if isinstance(values, list) else []


def _ignored(value):
    """Calls whose stray arguments a tool without parameters ignored; None for an older record."""
    return sum(isinstance(entry, dict) for entry in value) if isinstance(value, list) else None


def _dict(row, key):
    return row.get(key) if isinstance(row.get(key), dict) else {}


def resolve(store, session):
    """The checkpoint key of a Home session ID or of an Egin checkpoint ID."""
    ident(session)
    row = store.get("interactive_sessions", session)
    alias = row.get("egin_id") if isinstance(row, dict) else archived_checkpoint(store, session)
    for key in ([alias] if isinstance(alias, str) else []) + [session]:
        if store.get(NAMESPACE, ident(key)) is not None or store.get("egin_sessions", key) is not None:
            return key
    if isinstance(alias, str):
        raise Blocked(f"Session '{session}' has not run a model step yet; nothing to trace")
    raise Blocked(f"Unknown session '{session}'. List Home sessions with `amazonia sessions`; "
                  "the egin_checkpoint ID it shows is also accepted")


def _logged_row(step, known):
    usage, native, context = _dict(step, "usage"), _dict(step, "native_context"), _dict(step, "context")
    changed, flagged = step.get("system_message_changed"), step.get("reply_after_failed_execution")
    cut = _number(step.get("output_truncated"))
    return {"step": _number(step.get("step")), "started_at": _number(step.get("started_at")),
            "started": _iso(_number(step.get("started_at"))), "duration_ms": _number(step.get("duration_ms")),
            "model_ms": _number(step.get("model_ms")), "status": clean_status(step.get("status")),
            "reason": clean_reason(step.get("reason")), "turn_event_start": _number(step.get("turn_event_start")),
            **{label: _number(usage.get(label)) for label in COUNTERS.values()},
            "tools": _list(step.get("tools"), lambda name: clean_tool(name, known)), "tool_results": _number(step.get("tool_results")) or 0,
            "error_codes": _list(step.get("error_codes"), clean_code),
            "context": {k: context[k] for k in CONTEXT if _number(context.get(k)) is not None
                        or isinstance(context.get(k), bool)} or None,
            "native_context": {k: _number(native.get(k)) or 0 for k in NATIVE},
            "http_status": _number(step.get("http_status")),
            "read_only_dispatches": _number(step.get("read_only_dispatches")),
            "unsafe_dispatches": _number(step.get("unsafe_dispatches")),
            "ignored_arguments": _ignored(step.get("ignored_arguments")),
            "system_message_changed": changed if isinstance(changed, bool) else None,
            "reply_after_failed_execution": flagged if isinstance(flagged, bool) else None,
            "output_truncated": cut,
            "cut_tool_calls_dispatched": (_list(step.get("cut_tool_calls_dispatched"), lambda name: clean_tool(name, known))
                                          if isinstance(step.get("cut_tool_calls_dispatched"), list) else None)}


def _call_row(number, event):
    usage = _dict(event, "usage")
    reasoning, at = event.get("reasoning"), _number(event.get("at"))
    return {"call": number, "ended": _iso(at / 1000 if at else None), "model_ms": _number(event.get("ms")),
            "tool_ms": None, "model": safe_name(event.get("model"), None),
            **{name: _number(usage.get(name.split("_")[0])) for name in TOKENS},
            "reasoning_bytes": len(reasoning.encode("utf-8")) if isinstance(reasoning, str) else 0,
            "tools": [], "tool_results": 0, "error_codes": []}


def _reconstructed_rows(events):
    """One row per Egin `assistant` event (one model call) with the tool events that followed it."""
    rows, groups, started = [], [], {}
    for event in events:
        kind = event.get("type")
        if kind == "assistant":
            rows.append(_call_row(len(rows) + 1, event))
            groups.append([])
        elif rows and kind in ("tool_call", "tool_result"):
            groups[-1].append(event)
            at, call = _number(event.get("at")), event.get("call_id")
            if kind == "tool_call" and at is not None:
                started[call] = at
            elif call in started and at is not None and at >= started[call]:
                rows[-1]["tool_ms"] = (rows[-1]["tool_ms"] or 0) + at - started.pop(call)
    for row, group in zip(rows, groups):
        row["tools"], row["tool_results"], row["error_codes"] = tool_activity(group)
    return rows


def _sum(rows, name):
    known = [row[name] for row in rows if _number(row.get(name)) is not None]
    return sum(known) if known else "n/a"


def _tool_totals(rows):
    codes = Counter(code for row in rows for code in row["error_codes"])
    results = sum(row["tool_results"] for row in rows)
    errors = sum(codes.values())
    return {"tool_calls": sum(len(row["tools"]) for row in rows), "tool_results": results,
            "tool_errors": errors, "tool_error_rate": round(errors / results, 4) if results else "n/a",
            "tool_errors_by_code": dict(sorted(codes.items(), key=lambda item: (-item[1], item[0])))}


def _token_totals(rows):
    totals = {name: _sum(rows, name) for name in TOKENS}
    prompt, cached = totals["prompt_tokens"], totals["cached_tokens"]
    totals["cached_share"] = round(cached / prompt, 4) if prompt != "n/a" and cached != "n/a" and prompt else "n/a"
    return totals


def _http_totals(rows):
    """Final statuses seen; a class with none seen is n/a, never 0 (an outage may look like a timeout)."""
    statuses = Counter(str(row["http_status"]) for row in rows if row["http_status"] is not None)
    by_429 = statuses.get("429", 0)
    by_5xx = sum(n for code, n in statuses.items() if code.startswith("5"))
    return {"final_http_status": dict(sorted(statuses.items())),
            "steps_ended_by_429": by_429 or "n/a", "steps_ended_by_5xx": by_5xx or "n/a",
            "process_timeout_steps": sum(row["reason"] == "process_timeout" for row in rows)}


def _logged_totals(rows):
    compacted = [row["context"] for row in rows if row["context"] and row["context"].get("compacted") is True]
    return {"steps": len(rows), "stopped_steps": sum(row["status"].startswith("stopped") for row in rows),
            "failed_steps": sum(row["status"] == "failed" for row in rows),
            "duration_ms": _sum(rows, "duration_ms"), "model_ms": _sum(rows, "model_ms"),
            "egin_wall_ms": _sum(rows, "egin_wall_ms"), "model_calls": _sum(rows, "model_calls"),
            **_token_totals(rows), **_tool_totals(rows), "compactions": len(compacted),
            # Bytes compaction removed; stripping earlier reasoning in the same step is counted apart.
            "compaction_bytes_removed": sum((c.get("bytes_before") or 0) - (c.get("bytes_after") or 0)
                                            - (c.get("bytes_stripped") or 0) for c in compacted),
            "reasoning_bytes_stripped": sum((row["context"] or {}).get("reasoning_bytes_removed") or 0 for row in rows),
            **{"native_" + k: sum(row["native_context"][k] for row in rows) for k in NATIVE},
            "system_message_changes": sum(row["system_message_changed"] is True for row in rows),
            "system_message_comparable_steps": sum(row["system_message_changed"] is not None for row in rows),
            "ignored_argument_calls": sum(row["ignored_arguments"] or 0 for row in rows),
            "replies_after_failed_execution": sum(row["reply_after_failed_execution"] is True for row in rows),
            "truncated_outputs": sum(row["output_truncated"] or 0 for row in rows),
            "cut_tool_calls_dispatched": sum(len(row["cut_tool_calls_dispatched"] or []) for row in rows),
            **_http_totals(rows)}


def _reconstructed_totals(state, events, rows):
    usage, stats = _dict(state, "context_usage"), _dict(state, "stats")
    native = native_context(events)
    return {"model_calls": len(rows), "model_ms": _sum(rows, "model_ms"), "tool_ms": _sum(rows, "tool_ms"),
            **_token_totals(rows), **_tool_totals(rows),
            "reasoning_bytes": sum(row["reasoning_bytes"] for row in rows),
            "compactions": _number(usage.get("compactions")) or 0,
            **{"native_" + k: native[k] for k in NATIVE},
            "egin_stats": {k: stats[k] for k in COUNTERS if _number(stats.get(k)) is not None}}


def _last(rows, last, head):
    """The newest `last` rows; the totals are labelled partial only when rows were dropped."""
    head["totals_scope"] = f"last {last}" if last and len(rows) > last else "all"
    return rows[-last:] if last else rows


def build(store, session, *, last=None):
    """The trace report of one session as a JSON-ready dict."""
    key = resolve(store, session)
    head = {"session": session, "checkpoint": key}
    log = store.get(NAMESPACE, key)
    if isinstance(log, dict) and isinstance(log.get("steps"), list):
        known = log.get("capabilities")
        known = {c for c in known if isinstance(c, str)} if isinstance(known, list) else None
        rows = _last([_logged_row(step, known) for step in log["steps"] if isinstance(step, dict)], last, head)
        return {**head, "mode": "logged", "steps": rows, "totals": _logged_totals(rows),
                "unavailable": UNAVAILABLE, "note": OUTAGE}
    state = store.get("egin_sessions", key) or {}
    events = [e for e in state.get("events", []) if isinstance(e, dict)] if isinstance(state, dict) else []
    rows = _last(_reconstructed_rows(events), last, head)
    return {**head, "mode": "reconstructed", "note": RECONSTRUCTED, "steps": rows,
            "totals": _reconstructed_totals(state, events, rows), "unavailable": UNAVAILABLE_RECONSTRUCTED}


def _value(value):
    return "n/a" if value is None else str(value)


def _seconds(ms):
    return "n/a" if ms is None else f"{ms / 1000:.1f}"


def _codes(values):
    return ",".join(f"{code}x{n}" if n > 1 else code for code, n in Counter(values).items()) or "-"


def _context(context):
    if context is None:
        return "n/a"
    if not context.get("compacted"):
        return "-"
    return f"{context.get('bytes_before')}->{context.get('bytes_after')}B"


def _native(native):
    return ",".join(f"{name} {native[name]}" for name in NATIVE if native.get(name)) or "-"


def _tokens(row):
    return " ".join(f"{_value(row[name]):>7}" for name in TOKENS)


def _logged_line(row):
    start = row["started"][11:19] if row["started"] else "n/a"
    status = row["status"] + (":" + row["reason"] if row["reason"] else "")
    system = {None: "n/a", True: "changed", False: "same"}[row["system_message_changed"]]
    return (f"{_value(row['step']):>5} {start:>8} {_seconds(row['duration_ms']):>6} {_seconds(row['model_ms']):>7} "
            f"{status:<22} {_tokens(row)}  {_codes(row['tools']):<24} {_codes(row['error_codes']):<22} "
            f"{_context(row['context']):<18} {_native(row['native_context']):<10} "
            f"{_value(row['http_status']):>4} {system}")


def _reconstructed_line(row):
    ended = row["ended"][11:19] if row["ended"] else "n/a"
    return (f"{row['call']:>5} {ended:>8} {_seconds(row['model_ms']):>7} {_seconds(row['tool_ms']):>6} "
            f"{_tokens(row)} {row['reasoning_bytes']:>8}  {_codes(row['tools']):<28} {_codes(row['error_codes'])}")


def _common_text(t, logged):
    codes = ", ".join(f"{code} {n}" for code, n in t["tool_errors_by_code"].items()) or "none"
    removed = f" removing {t['compaction_bytes_removed']} bytes" if logged else ""
    return [f"Tokens: prompt {t['prompt_tokens']}, cached {t['cached_tokens']} (share {t['cached_share']}), "
            f"completion {t['completion_tokens']}, reasoning {t['reasoning_tokens']}",
            f"Tools: {t['tool_calls']} calls, {t['tool_results']} results, {t['tool_errors']} errors "
            f"(rate {t['tool_error_rate']}); by code: {codes}",
            f"Context: {t['compactions']} AMAZONIA compactions{removed}; Egin elided {t['native_elided']} "
            f"outputs, summarised {t['native_summarised']} messages, {t['native_model_timeouts']} model "
            f"timeouts, {t['native_model_stalls']} stalls"]


def _logged_text(t):
    statuses = ", ".join(f"{code} x{n}" for code, n in t["final_http_status"].items()) or "none seen"
    return [f"Reasoning stripped before the last request: {t['reasoning_bytes_stripped']} bytes",
            f"System message: changed in {t['system_message_changes']} of "
            f"{t['system_message_comparable_steps']} comparable steps",
            f"Ignored arguments: {t['ignored_argument_calls']} call{'' if t['ignored_argument_calls'] == 1 else 's'} "
            "to tools without parameters had their arguments ignored",
            f"Replies after a failed last execution: {t['replies_after_failed_execution']}",
            f"Model outputs cut off at the output cap: {t['truncated_outputs']}; cut tool calls that still "
            f"ran: {t['cut_tool_calls_dispatched']}",
            f"HTTP: final status of model calls Egin gave up on: {statuses} "
            f"(429: {t['steps_ended_by_429']}, 5xx: {t['steps_ended_by_5xx']})",
            f"Note: {OUTAGE} ({t['process_timeout_steps']} process_timeout steps here)"]


def _totals_text(report):
    t, logged = report["totals"], report["mode"] == "logged"
    label = "Totals" + (f" ({report['totals_scope']})" if report["totals_scope"] != "all" else "")
    if logged:
        head = (f"{label}: {t['steps']} steps ({t['stopped_steps']} stopped, {t['failed_steps']} failed), wall "
                f"{_value(t['duration_ms'])} ms, model {_value(t['model_ms'])} ms, Egin {_value(t['egin_wall_ms'])} "
                f"ms, {_value(t['model_calls'])} model calls")
    else:
        head = (f"{label}: {t['model_calls']} model calls, model {_value(t['model_ms'])} ms, tools "
                f"{_value(t['tool_ms'])} ms, reasoning text {t['reasoning_bytes']} bytes")
    lines = [head, *_common_text(t, logged), *(_logged_text(t) if logged else [])]
    return lines + [f"Unavailable: {name} {text}" for name, text in report["unavailable"].items()]


def render(report):
    """A compact text table plus totals."""
    rows = report["steps"]
    tokens = f"{'prompt':>7} {'cached':>7} {'compl':>7} {'reas_t':>7}"
    if report["mode"] == "logged":
        title = f"{len(rows)} logged steps"
        header = (f"{'step':>5} {'start':>8} {'dur_s':>6} {'model_s':>7} {'status':<22} {tokens}  {'tools':<24} "
                  f"{'errors':<22} {'compaction':<18} {'native':<10} {'http':>4} sys_msg")
        lines = [_logged_line(row) for row in rows]
    else:
        title = f"{len(rows)} model calls, {RECONSTRUCTED}"
        header = (f"{'call':>5} {'ended':>8} {'model_s':>7} {'tool_s':>6} {tokens} {'r_bytes':>8}  "
                  f"{'tools':<28} errors")
        lines = [_reconstructed_line(row) for row in rows]
    return "\n".join([f"Trace of session {report['session']} (checkpoint {report['checkpoint']}): {title}",
                      header, *lines, *_totals_text(report)])


def trace_command(state, session, *, as_json=False, last=None):
    """Entry point for the CLI; refuses to create a missing state directory."""
    if last is not None and last < 1:
        raise ValueError("Use --last with a positive number of steps")
    if not Path(state).expanduser().is_dir():
        raise Blocked("No AMAZONIA state directory at --state")
    report = build(Store(Path(state)), session, last=last)
    return json.dumps(report, indent=2) if as_json else render(report)
