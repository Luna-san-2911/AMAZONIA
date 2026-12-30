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
from contextlib import contextmanager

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
# Fields an event may carry besides its required ones; any other field is a grammar violation.
OPTIONAL = {
    "turn_started": ("text",),
    "compacted": ("compactions",),
    "error": ("http_status",),
    "turn_finished": ("warnings",),
}
# The order grammar. A stream is a sequence of units; each unit starts with an opener while no turn
# is open, and a user turn ends with exactly one `turn_finished`. The tracker below enforces these
# rules; the id names the rule in a violation and in the documentation generated from this list.
RULES = (
    ("opens", "A unit starts with `turn_started` (a user turn or an auto-continue slice) or "
              "`approval_result` (an approval, with or without a follow-up turn); nothing else may "
              "arrive while no unit is open."),
    ("one-finish", "A turn ends with exactly one `turn_finished`; it is the last event of the turn, and "
                   "no event follows it until the next opener."),
    ("slices", "`turn_started` may not arrive inside an open turn, except as the next slice right after "
               "`slice_ended`; that slice's `turn_started` has no `text`, and a `turn_started` without "
               "`text` is only valid there. After `slice_ended` only `turn_started` (the next slice), "
               "`error` or `turn_finished` may follow."),
    ("steps", "`step_committed` follows a `model_waiting` of its own step. `context` follows a "
              "`step_committed` (or the `compacted` it caused). `compacted` follows `turn_started`, "
              "`approval_result` or `step_committed`."),
    ("compactions", "When `context.usage.compactions` rises, a `compacted` event with that count has "
                    "been sent before it."),
    ("fields", "An event carries its required fields and at most the optional ones listed."),
)
RULE_IDS = tuple(rule for rule, _ in RULES)
OPENERS = ("turn_started", "approval_result")
# Event types that may come directly after another, where the grammar restricts a successor.
AFTER_SLICE = ("turn_started", "error", "turn_finished")
COMPACTED_AFTER = ("turn_started", "approval_result", "step_committed")
CONTEXT_AFTER = ("step_committed", "compacted")
STRICT = False  # tests switch it on: a violation then raises instead of being only recorded
# Codes of `turn_finished.warnings`, the notes the terminal prints under a reply.
WARNINGS = ("cut_tool_calls_dispatched", "cut_unsafe_dispatch", "last_tool_failed",
            "reply_after_failed_execution", "reply_truncated")



class EventError(ValueError):
    """A malformed event; display-only, so it never reaches a model as a tool error."""


class GrammarError(EventError):
    """An event that is well formed but arrives where the order grammar does not allow it."""


@contextmanager
def strict():
    """Make every EventBus raise GrammarError on a violation inside the block (for tests)."""
    global STRICT
    before, STRICT = STRICT, True
    try:
        yield
    finally:
        STRICT = before


class Grammar:
    """Tracks the order rules over one stream of events, one `feed` per event.

    `compactions` is the count the session already had when the stream starts.
    `feed` returns the violations of that event as (rule id, text) pairs.
    """

    def __init__(self, compactions=0):
        self.state, self.waiting, self.announced = "idle", False, compactions
        self.previous = None

    def feed(self, event):
        kind, found = event.get("type"), []
        allowed = set(COMMON) | set(SCHEMA.get(kind, ())) | set(OPTIONAL.get(kind, ()))
        extra = sorted(set(event) - allowed)
        if extra:
            found.append(("fields", f"{kind} carries unlisted field(s) {', '.join(extra)}"))
        found += self._order(kind, event)
        self.previous = kind
        return found

    def _order(self, kind, event):
        state, found = self.state, []
        if state == "idle":
            if kind not in OPENERS:
                found.append(("opens" if self.previous != "turn_finished" else "one-finish",
                              f"{kind} arrived with no open turn"
                              + (" (after turn_finished)" if self.previous == "turn_finished" else "")))
            if kind == "turn_started" and "text" not in event:
                found.append(("slices", "a continuation slice (turn_started without text) began with no "
                                        "slice_ended before it"))
            if kind in OPENERS:
                self.state = "turn" if kind == "turn_started" else "unit"
            self.waiting = False
            return found
        if kind == "turn_finished":
            self.state = "idle"
            return found
        if state == "unit" and kind not in OPENERS:
            self.state = "turn"
        if state == "sliced":
            if kind not in AFTER_SLICE:
                found.append(("slices", f"{kind} arrived after slice_ended with no new slice"))
            if kind == "turn_started" and "text" in event:
                found.append(("slices", "a continuation slice must omit text"))
            self.waiting = False
            self.state = "turn" if kind == "turn_started" else "sliced"
            return found
        if kind == "turn_started" and state == "turn":
            found.append(("slices", "turn_started inside an open turn without slice_ended before it"))
        elif kind == "turn_started":
            self.state = "turn"  # an approval without a follow-up ended; a new user turn begins
        elif kind == "approval_result" and state == "turn":
            found.append(("opens", "approval_result inside an open turn"))
        elif kind == "slice_ended":
            self.state = "sliced"
        found += self._steps(kind, event)
        return found

    def _steps(self, kind, event):
        found = []
        if kind == "model_waiting":
            self.waiting = True
        elif kind == "step_committed":
            if not self.waiting:
                found.append(("steps", "step_committed without a model_waiting for its step"))
            self.waiting = False
        elif kind == "compacted":
            if self.previous not in COMPACTED_AFTER:
                found.append(("steps", f"compacted after {self.previous}"))
            count = event.get("compactions")
            if type(count) is int:
                self.announced = max(self.announced, count)
        elif kind == "context":
            if self.previous not in CONTEXT_AFTER:
                found.append(("steps", f"context after {self.previous}"))
            usage = event.get("usage")
            count = usage.get("compactions") if isinstance(usage, dict) else None
            if type(count) is int:
                if count > self.announced:
                    found.append(("compactions", f"context reports {count} compactions but {self.announced} "
                                                 "were announced by compacted events"))
                self.announced = max(self.announced, count)
        return found


def check_order(events, compactions=0):
    """Every grammar violation in a finished stream of events, as (rule id, text) pairs."""
    grammar, found = Grammar(compactions), []
    for event in events:
        try:
            validate(event)
        except EventError as exc:
            found.append(("fields", str(exc)))
        else:
            found += grammar.feed(event)
    if grammar.state in ("turn", "sliced"):
        found.append(("one-finish", "the stream ended before turn_finished"))
    return found


def render_grammar():
    """The event section of docs/DEPLOYMENT.md, generated from SCHEMA, OPTIONAL and RULES."""
    lines = ["| Event | Required fields | Optional fields |", "|---|---|---|"]
    for kind, fields in SCHEMA.items():
        required = ", ".join(f"`{f}`" for f in fields) or "none"
        optional = ", ".join(f"`{f}`" for f in OPTIONAL.get(kind, ())) or "none"
        lines.append(f"| `{kind}` | {required} | {optional} |")
    lines += ["", "Every event also carries " + ", ".join(f"`{f}`" for f in COMMON) + ". Order rules:", ""]
    lines += [f"- **{rule}**: {text}" for rule, text in RULES]
    return "\n".join(lines)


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
    """Builds, validates and delivers events for one session; never raises into a turn.

    Every event is also checked against the order grammar. A violation is recorded in
    `violations` and the event is still delivered; with `strict` (default: the module switch the
    tests turn on) it raises GrammarError after delivery. `compactions` is the session's count
    when this bus starts, which `context.usage.compactions` is compared against.
    """

    def __init__(self, session, sink=None, *, compactions=0, strict=None):
        self.session, self.sink = session, sink
        self.sink_errors = 0
        self.grammar, self.violations = Grammar(compactions), []
        self.strict = strict

    @property
    def errors(self):
        """Dropped events: validation failures and sink failures (also inside a MultiSink)."""
        return self.sink_errors + getattr(self.sink, "errors", 0)

    def emit(self, kind, **fields):
        try:
            event = validate({"type": kind, "session": self.session, "seq": next_seq(),
                              "at": round(time.time(), 3), **fields})
        except Exception:  # noqa: BLE001 - display must never fail a turn
            self.sink_errors += 1
            return None
        problems = self.grammar.feed(event)
        self.violations += problems
        if self.sink is not None:
            try:
                self.sink(event)
            except Exception:  # noqa: BLE001 - one broken sink must not starve the others
                self.sink_errors += 1
                event = None
        if problems and (STRICT if self.strict is None else self.strict):
            raise GrammarError("; ".join(f"{rule}: {text}" for rule, text in problems))
        return event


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
