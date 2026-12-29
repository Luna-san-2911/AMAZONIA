"""One event stream that every surface renders (terminal, JSONL, later ACP).

Events may carry content (tool arguments, result excerpts, assistant text) because they go only
to the operator's own surfaces, never to telemetry or the step log. A sink can fail without
affecting a turn: `EventBus.emit` swallows and counts every sink and validation error.
"""
from __future__ import annotations

import itertools
import json
import threading
import time

EXCERPT = 600
STOPS = ("end_turn", "budget", "blocked", "waiting_approval")
AWAITING = ("auto", "client", "terminal")

# The closed set of event types and the fields each one must carry besides the common four.
SCHEMA = {
    "turn_started": (),
    "model_waiting": (),
    "assistant_text": ("text",),
    "tool_started": ("name", "arguments"),
    "tool_finished": ("name", "ok", "error_code", "excerpt"),
    "step_committed": ("usage",),
    "context": ("usage",),
    "compacted": (),
    "proposal": ("id", "action", "effect_class", "fingerprint", "awaiting"),
    "approval_result": ("id", "status"),
    "slice_ended": ("reason",),
    "turn_finished": ("text", "stop"),
    "error": ("message",),
}
COMMON = ("type", "session", "seq", "at")
# Codes of `turn_finished.warnings`, the notes the terminal prints under a reply.
WARNINGS = ("cut_tool_calls_dispatched", "cut_unsafe_dispatch", "last_tool_failed",
            "reply_after_failed_execution", "reply_truncated")



class EventError(ValueError):
    """A malformed event; display-only, so it never reaches a model as a tool error."""


_seq = itertools.count(1)
_seq_lock = threading.Lock()


def next_seq():
    """Monotonic within this process, shared by every bus so interleaved sessions stay ordered."""
    with _seq_lock:
        return next(_seq)


def excerpt(value, limit=EXCERPT):
    """A short, bounded text form of a tool result for display."""
    if not isinstance(value, str):
        try:
            value = json.dumps(value, ensure_ascii=False, default=str)
        except (TypeError, ValueError):
            value = repr(value)
    return value if len(value) <= limit else value[:limit - 1] + "…"


def validate(event):
    """Raise EventError (a ValueError) unless `event` is a well-formed member of the closed event set."""
    if not isinstance(event, dict):
        raise EventError("An event is a dict")
    kind = event.get("type")
    if kind not in SCHEMA:
        raise EventError(f"Unknown event type: {kind!r}")
    for key in COMMON + SCHEMA[kind]:
        if key not in event:
            raise EventError(f"Event {kind} lacks {key}")
    if type(event["seq"]) is not int or event["seq"] < 1:
        raise EventError("Event seq must be a positive integer")
    if not isinstance(event["session"], str) or not isinstance(event["at"], (int, float)):
        raise EventError("Event session must be text and at a timestamp")
    if kind == "tool_finished" and (type(event["ok"]) is not bool or len(str(event["excerpt"])) > EXCERPT):
        raise EventError("tool_finished needs a boolean ok and an excerpt of at most 600 characters")
    if kind == "proposal" and event["awaiting"] not in AWAITING:
        raise EventError("proposal awaiting must be auto, client or terminal")
    if kind == "turn_finished" and event["stop"] not in STOPS:
        raise EventError("turn_finished stop must be one of " + ", ".join(STOPS))
    if kind == "turn_finished" and not set(event.get("warnings", ())) <= set(WARNINGS):
        raise EventError("turn_finished warnings must be codes from " + ", ".join(WARNINGS))
    return event


def turn_warnings(reply):
    """The warning codes for a reply, decided exactly as chat_display._display_turn prints them."""
    task = (reply or {}).get("task") or {}
    found = []
    if task.get("cut_tool_calls_dispatched"):
        found.append("cut_tool_calls_dispatched")
        if task.get("cut_unsafe_dispatch"):
            found.append("cut_unsafe_dispatch")
    if task.get("phase") == "blocked" and not task.get("cut_unsafe_dispatch"):
        found.append("last_tool_failed")
    if task.get("reply_after_failed_execution"):
        found.append("reply_after_failed_execution")
    if task.get("reply_truncated"):
        found.append("reply_truncated")
    return found


WARNING_TEXT = {
    "cut_tool_calls_dispatched": "a tool call cut off at the model's output limit still ran; this turn is not complete.",
    "cut_unsafe_dispatch": "it may have changed something: check the result before relying on this answer.",
    "last_tool_failed": "the last tool failed; check the result before relying on this answer.",
    "reply_after_failed_execution": "the last execution in this turn failed; the reply may overstate success.",
    "reply_truncated": "the reply was cut off at the model's output limit; it is incomplete.",
}


class JsonlSink:
    """One JSON line per event, flushed at once so a reader sees every step live."""

    def __init__(self, stream):
        self.stream = stream

    def __call__(self, event):
        self.stream.write(json.dumps(event, ensure_ascii=False, default=str) + "\n")
        self.stream.flush()


class TerminalSink:
    """Adapts events to the terminal's existing activity display (`notify(phase, name)`)."""

    def __init__(self, notify):
        self.notify, self._open = notify, set()

    def __call__(self, event):
        kind = event["type"]
        if kind == "model_waiting":
            self.notify("model_waiting", "")
        elif kind == "tool_started":
            self._open.add(event["name"])
            self.notify("tool_started", event["name"])
        elif kind == "tool_finished" and event["name"] in self._open:
            # A call refused before dispatch has no start and the display never showed it.
            self._open.discard(event["name"])
            self.notify("tool_finished" if event["ok"] else "tool_failed", event["name"])


class MultiSink:
    def __init__(self, *sinks):
        self.sinks = [s for s in sinks if s is not None]

    def __call__(self, event):
        for sink in self.sinks:
            try:
                sink(event)
            except Exception:  # noqa: BLE001 - one broken sink must not starve the others
                self.errors = getattr(self, "errors", 0) + 1


class EventBus:
    """Builds, validates and delivers events for one session; never raises into a turn."""

    def __init__(self, session, sink=None):
        self.session, self.sink = session, sink
        self.sink_errors = 0

    @property
    def errors(self):
        """Dropped events: validation failures and sink failures (also inside a MultiSink)."""
        return self.sink_errors + getattr(self.sink, "errors", 0)

    def emit(self, kind, **fields):
        try:
            event = validate({"type": kind, "session": self.session, "seq": next_seq(),
                              "at": round(time.time(), 3), **fields})
            if self.sink is not None:
                self.sink(event)
            return event
        except Exception:  # noqa: BLE001 - display must never fail a turn
            self.sink_errors += 1
            return None


class Observer:
    """The `progress` callable of a turn, with a richer `event(kind, **fields)` channel.

    As a callable it keeps the legacy (phase, name) contract; the extra channel carries
    tool arguments and result excerpts, which the legacy contract never did.
    """

    def __init__(self, bus):
        self.bus = bus

    def __call__(self, phase, name=""):
        if phase == "model_waiting":
            self.bus.emit("model_waiting")

    def event(self, kind, **fields):
        self.bus.emit(kind, **fields)


def emit_event(observer, kind, **fields):
    """Send one event through `observer.event` if it has that channel; never raises."""
    channel = getattr(observer, "event", None)
    if channel is not None:
        try:
            channel(kind, **fields)
        except Exception:  # noqa: BLE001
            pass
