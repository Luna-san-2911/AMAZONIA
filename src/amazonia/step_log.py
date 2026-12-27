"""Per-step native telemetry, kept beside the Egin checkpoint and never inside it.

One bounded record per completed, stopped or failed `egin step`: wall time, Egin's own
usage counters and model-call time, tool names and error codes from closed sets, the count
and identifier-like names of stray keys a tool without parameters ignored, context
preparation, the final HTTP status of a model call Egin gave up on, a digest of the system
message, whether the final reply followed a failed last execution, how many model outputs used the
session's whole output cap (cut off), and the names of tools whose cut calls still ran. No message content, tool argument values or outputs, paths or provider error
text is stored. The record is written after the checkpoint, and a failure to write it is
reported and never fails the turn.
"""
from __future__ import annotations

import json
import re
import time

from .storage import digest
from .telemetry import report_event
from .route_context import cut_dispatches, output_cut
from .tool_errors import CODES

NAMESPACE = "egin_step_log"
CAP = 2000
# Egin Stats fields (store.rs) and the names the log gives their per-step deltas.
COUNTERS = {"prompt_tokens": "prompt_tokens", "cached_tokens": "cached_tokens",
            "completion_tokens": "completion_tokens", "reasoning_tokens": "reasoning_tokens",
            "model_calls": "model_calls", "tool_calls": "tool_calls", "wall_ms": "egin_wall_ms"}
# Egin's own tool names at the pinned revision (tools/mod.rs, tools/mcp.rs, agent/output.rs).
EGIN_TOOLS = frozenset({"bash", "read_file", "write_file", "edit_file", "search_files", "web_search",
                        "you_web_search", "web_fetch", "you_web_extract", "plan", "memory", "skill", "task", "helper",
                        "ask_user", "final_answer", "tool_search", "tool_call"})
# Egin names an MCP tool <connection>__<tool>; the connection file is amazonia.toml.
PREFIX = "amazonia__"
# Step statuses: Egin's own (agent/step.rs) and the three AMAZONIA adds for steps it ended.
STATUSES = frozenset({"running", "done", "waiting", "error", "cancelled", "idle",
                      "stopped", "stopped_unreconciled", "failed"})
REASONS = frozenset({"native_exit", "native_error", "process_timeout"})
# Classes for errors without a ToolError code, shared with scripts/r38_metrics.py.
CLASSES = frozenset({"other", "opaque", "unparsed"})
OPAQUE = re.compile(r"error:?\s*Capability failed: [A-Za-z_][\w.]*")
# Bridge answers that do not prove the called name is a registered capability.
_UNVERIFIED = {"TOOL_NOT_AUTHORIZED", "CALL_BUDGET_EXHAUSTED", *CLASSES}
_NAME = re.compile(r"[\w.:\-]{1,80}")
_CAPABILITY = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,63}")
_EXCEPTION = re.compile(r"[A-Z][A-Za-z]{0,63}")
_HTTP = re.compile(r"\bmodel call failed: (\d{3})\b")


def safe_name(value, fallback="unknown"):
    """Only identifier-like names leave a record; host-like dotted names become "other".

    For values AMAZONIA or the operator chose (statuses, reasons, model IDs), never for
    model-written tool names or error codes: those use the closed sets below.
    """
    if not isinstance(value, str) or not _NAME.fullmatch(value):
        return fallback
    return "other" if value.count(".") >= 2 else value


def clean_status(status):
    return status if isinstance(status, str) and status in STATUSES else "other"


def clean_reason(reason):
    """A stop reason AMAZONIA sets, or an exception class name; None stays None."""
    if reason is None:
        return None
    ok = isinstance(reason, str) and (reason in REASONS or _EXCEPTION.fullmatch(reason))
    return reason if ok else "other"


def clean_code(code):
    """A ToolError code or one of CLASSES; anything else becomes "other"."""
    return code if isinstance(code, str) and (code in CODES or code in CLASSES) else "other"


def clean_tool(name, known=None):
    """An Egin tool name or an AMAZONIA capability (one of `known` when given); else "other"."""
    if not isinstance(name, str):
        return "other"
    if name in EGIN_TOOLS:
        return name
    capability = name[len(PREFIX):] if name.startswith(PREFIX) else ""
    accepted = capability in known if known is not None else bool(_CAPABILITY.fullmatch(capability))
    return name if capability and accepted else "other"


def error_code(output):
    """A failed tool result's code; "opaque" for a bare "Capability failed: X", else "unparsed"."""
    try:
        data = json.loads(output.split(":", 1)[1])
    except (IndexError, ValueError):
        data = None
    if not isinstance(data, dict):
        return "opaque" if OPAQUE.fullmatch(output.strip()) else "unparsed"
    error = data.get("error")
    code = (error if isinstance(error, dict) else data).get("code")
    return "unparsed" if code is None else clean_code(code)


def _count(value):
    return type(value) is int and value >= 0


def tool_activity(events, known=None):
    """Tool names called, tool results returned and the error codes among them.

    With `known` (the session's capability names) a name is checked against it. Without it
    (an old checkpoint) an `amazonia__` name is kept only when the bridge answered that call
    as a registered capability, so a model-invented name never survives.
    """
    events = [e for e in events if isinstance(e, dict)]
    results = [e for e in events if e.get("type") == "tool_result"]
    errors, answered = [], set()
    for event in results:
        output = event.get("output")
        code = error_code(output) if isinstance(output, str) and output.startswith("error") else None
        if code:
            errors.append(code)
        if isinstance(output, str) and code not in _UNVERIFIED:
            answered.add(event.get("call_id"))
    tools = []
    for event in events:
        if event.get("type") == "tool_call":
            name = clean_tool(event.get("tool"), known)
            verified = known is not None or name in EGIN_TOOLS or event.get("call_id") in answered - {None}
            tools.append(name if verified else "other")
    return tools, len(results), errors


def native_context(events):
    """Egin's own context events: elided tool outputs, summarised messages, cut model calls."""
    found = {"elided": 0, "summarised": 0, "model_timeouts": 0, "model_stalls": 0}
    for event in events:
        kind = event.get("type") if isinstance(event, dict) else None
        if kind == "elided" and _count(event.get("count")):
            found["elided"] += event["count"]
        elif kind == "summarised" and _count(event.get("messages")):
            found["summarised"] += event["messages"]
        elif kind in ("model_timeout", "model_stalled"):
            found["model_timeouts" if kind == "model_timeout" else "model_stalls"] += 1
    return found


def model_ms(events):
    """Egin's own model-call time (the `ms` of its assistant events), or None."""
    times = [e["ms"] for e in events if isinstance(e, dict) and e.get("type") == "assistant" and _count(e.get("ms"))]
    return sum(times) if times else None


def http_status(events):
    """The HTTP status of a model call Egin stopped retrying; only the number is kept."""
    for event in reversed(events):
        if isinstance(event, dict) and event.get("type") == "error" and isinstance(event.get("message"), str):
            found = _HTTP.search(event["message"])
            if found:
                return int(found.group(1))
    return None


def usage_delta(before, after):
    """Actual counter deltas; a counter Egin did not report stays None, never 0."""
    before = before if isinstance(before, dict) else {}
    after = after if isinstance(after, dict) else {}
    delta = {}
    for name, label in COUNTERS.items():
        old, new = before.get(name, 0), after.get(name)
        delta[label] = new - old if _count(new) and _count(old) and old <= new else None
    return delta


def system_digest(messages):
    """A short digest of the first (system) message: shows prompt-prefix changes, never content."""
    if isinstance(messages, list) and messages and isinstance(messages[0], dict):
        return digest(messages[0])[:16]
    return None


def scan_output(response):
    """Stored events and the result in a step's raw output; unparseable lines are skipped."""
    events, result = [], None
    for line in (getattr(response, "stdout", "") or "").splitlines():
        try:
            value = json.loads(line)
        except ValueError:
            continue
        if isinstance(value, dict) and isinstance(value.get("event"), dict):
            events.append(value["event"])
        elif isinstance(value, dict) and isinstance(value.get("result"), dict):
            result = value["result"]
    if result is not None and isinstance(result.get("events"), list):
        events = result["events"]
    return events, result


class StepLog:
    """Record one entry per native step. `context` is filled by prepare_step(observe=...)."""

    def __init__(self, store, session, tools=(), ignored=None, output_limit=None):
        self.store, self.session, self.tools = store, session, frozenset(tools)
        # The checkpoint's pinned output cap (route_context); None counts no cut outputs.
        self.output_limit = output_limit
        # The bridge's ignored-argument records (Capabilities.ignored_arguments), appended per call.
        self.ignored = ignored
        self.context, self._start = {}, None

    def _report(self, phase, exc):
        try:
            report_event(self.store, "step_log", self.session, status=f"{phase}_failed:{type(exc).__name__}")
        except Exception:  # noqa: BLE001 - diagnostics must never fail a turn
            pass

    def begin(self, state, payload):
        """Note the step's start, Egin's counters and the system message before the call."""
        try:
            self._start = (time.time(), time.monotonic(), dict(state.get("stats") or {}),
                           system_digest(payload.get("messages")), state.get("turn_event_start"),
                           None if self.ignored is None else len(self.ignored))
        except Exception as exc:  # noqa: BLE001 - diagnostics must never fail a turn
            self._start = None
            self._report("begin", exc)

    def finish(self, status, *, result=None, response=None, reason=None, dispatches=None,
               failed_execution=None):
        """Append the step after the checkpoint write; report and swallow any failure.

        `failed_execution` is True when the turn's final reply followed a failed last
        execution (task_runtime.finish_turn); None for a step AMAZONIA did not commit.
        """
        try:
            if self._start is None:
                return  # begin already reported why this step has no record
            if result is None:
                events, result = scan_output(response)
            else:
                events = result["events"]
            record = self._record(status, reason, [e for e in events if isinstance(e, dict)], result)
            record["read_only_dispatches"], record["unsafe_dispatches"] = dispatches or (None, None)
            record["reply_after_failed_execution"] = failed_execution
            self._append(record)
        except Exception as exc:  # noqa: BLE001 - diagnostics must never fail a turn
            self._report("write", exc)
        finally:
            self.context, self._start = {}, None

    def _record(self, status, reason, events, result):
        started, clock, stats, system, turn, ignored = self._start
        tools, results, errors = tool_activity(events, self.tools)
        return {"started_at": round(started, 3), "ended_at": round(time.time(), 3),
                "duration_ms": int((time.monotonic() - clock) * 1000), "model_ms": model_ms(events),
                "status": status, "reason": reason, "turn_event_start": turn,
                "usage": usage_delta(stats, (result or {}).get("stats")),
                "tools": tools, "tool_results": results, "error_codes": errors,
                "context": dict(self.context) or None, "native_context": native_context(events),
                "http_status": http_status(events),
                "output_truncated": None if self.output_limit is None else
                sum(output_cut(event, self.output_limit) for event in events),
                "cut_tool_calls_dispatched": None if self.output_limit is None else
                [clean_tool(name, self.tools) for name in cut_dispatches(events, self.output_limit)],
                "ignored_arguments": None if ignored is None else [
                    {**entry, "tool": PREFIX + entry["tool"]} for entry in self.ignored[ignored:]],
                "system_message_digest": system_digest((result or {}).get("messages")) or system}

    def _append(self, record):
        log = self.store.get(NAMESPACE, self.session) or {}
        steps = log.get("steps") if isinstance(log.get("steps"), list) else []
        number = log["next"] if type(log.get("next")) is int else len(steps) + 1
        previous = steps[-1].get("system_message_digest") if steps and isinstance(steps[-1], dict) else None
        current = record["system_message_digest"]
        record.update(step=number,
                      system_message_changed=None if None in (previous, current) else previous != current)
        known = log.get("capabilities") if isinstance(log.get("capabilities"), list) else []
        capabilities = sorted({c for c in known if isinstance(c, str)} | self.tools)
        self.store.put(NAMESPACE, self.session, {"version": 1, "session": self.session, "next": number + 1,
                                                 "capabilities": capabilities, "steps": (steps + [record])[-CAP:]})
