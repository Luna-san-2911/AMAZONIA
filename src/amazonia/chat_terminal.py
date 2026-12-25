"""Terminal presentation of Home chat and observed runtime activity."""
from __future__ import annotations

from collections import deque
from contextlib import contextmanager, nullcontext
import os
import re
import sys
from time import monotonic

try:
    from rich.console import Console
    from rich.live import Live
    from rich.markdown import Markdown
    from rich.spinner import Spinner
    from rich.text import Text
except ImportError:  # A core-only install can still run chat in plain text.
    Console = None


_ESCAPES = re.compile(
    r"(?:\x1b\[|\x9b)[0-?]*[ -/]*[@-~]"
    r"|(?:\x1b\]|\x9d)[^\x07\x1b\x9c\r\n]*(?:\x07|\x1b\\|\x9c)?"
    r"|[\x00-\x08\x0b-\x1f\x7f-\x9f]"
    # Bidirectional embeddings, overrides and isolates can reorder what the operator reads.
    r"|[\u202a-\u202e\u2066-\u2069]"
)

_TOOLS = {
    "inspect_status": "Checking system status",
    "read_context": "Reading project context",
    "software_context": "Checking software and environments",
    "skill_library": "Reading the skill library",
    "propose": "Preparing an action proposal",
    "action_history": "Reading action receipts",
    "action_schema": "Checking action requirements",
    "review_science": "Reviewing scientific evidence",
}


def _terminal_text(value):
    return _ESCAPES.sub("", value.replace("\r\n", "\n"))


class ChatTerminal:
    def __init__(self, *, plain=False):
        styled = not plain and not os.environ.get("NO_COLOR") and os.environ.get("TERM") != "dumb"
        interactive = styled and all(stream.isatty() for stream in (sys.stdin, sys.stdout, sys.stderr))
        self.console = Console(force_terminal=None if interactive else False,
                               highlight=False, markup=False, emoji=False) if Console else None
        self.live_console = None
        if self.console and self.console.is_terminal and interactive:
            stderr = Console(stderr=True, highlight=False, markup=False, emoji=False)
            if stderr.is_terminal:
                self.live_console = stderr

    def line(self, value="", *, style=None):
        value = _terminal_text(value)
        if self.console:
            self.console.print(value, style=style, soft_wrap=True)
        else:
            print(value)

    def reply(self, message):
        self.line()
        self.line("AMAZONIA", style="bold green")
        message = _terminal_text(message)
        if self.console:
            self.console.print(Markdown(message, hyperlinks=False))
        else:
            self.line(message)

    def monitor(self, model, campaigns, receipts):
        self.line("Model and context", style="bold green")
        self.line(f"  {model['provider']} / {model['model']}  |  Tool check {model['probe'] or 'not recorded'}")
        context = model["context"]
        if "utilization_pct" in context:
            self.line(f"  {context['utilization_pct']}% of estimated input budget  |  "
                      f"{context.get('compactions', 0)} compactions")
        if model["usage"]:
            self.line("  " + "  |  ".join(f"{k.replace('_', ' ')} {v:,}" for k, v in model["usage"].items()))
        self.line("Saved campaigns", style="bold green")
        if not campaigns:
            self.line("  No campaign dispatches recorded.", style="dim")
        for row in campaigns:
            self.line(f"  {row['id']} on {row['host']}  |  {row['state'] or row['dispatch']}  |  "
                      f"Job {row['job'] or 'unknown'}")
        self.line("Action history  /work <id> rechecks evidence", style="bold green")
        if not receipts:
            self.line("  No actions recorded in this conversation.", style="dim")
        for row in receipts:
            self.line(f"  {row['action'].replace('_', ' ')}  |  {row['status']}  |  "
                      f"{row['verification']}  |  {row['id']}")

    def json(self, value):
        # JSON already escapes C0 controls. Escape DEL, C1 and bidirectional controls
        # without changing the decoded values shown by details or in a receipt.
        self.line(re.sub(r"[\x7f-\x9f\u202a-\u202e\u2066-\u2069]",
                         lambda match: f"\\u{ord(match[0]):04x}", value))

    @contextmanager
    def activity(self, label):
        activity = _Activity(label, self.live_console)
        with activity.display:
            activity.update(label)
            yield activity.notify
        if self.live_console:
            activity.summary()


class _Activity:
    def __init__(self, label, console):
        self.console = console
        self.label = label
        self.started = monotonic()
        self.tools = 0
        self.recent = deque(maxlen=3)
        if console:
            self.spinner = Spinner("line", style="green")
            self.display = Live(console=console, get_renderable=self.render,
                                transient=True, refresh_per_second=8,
                                redirect_stdout=False, redirect_stderr=False)
        else:
            self.display = nullcontext()

    def render(self):
        elapsed = monotonic() - self.started
        self.spinner.update(text=Text(f"{self.label}  [{elapsed:.1f}s]", style="dim"))
        if self.recent:
            from rich.console import Group
            return Group(Text("  " + "  /  ".join(self.recent), style="dim"), self.spinner)
        return self.spinner

    def update(self, label):
        self.label = label
        if not self.console:
            print(f"  {label}", file=sys.stderr, flush=True)

    def notify(self, phase, name):
        if phase == "model_waiting":
            self.update("Waiting for the model")
            return
        tool = name.replace("_", " ")
        if phase == "tool_started":
            self.tools += 1
            self.update(_TOOLS.get(name, f"Running {tool}"))
        elif phase in {"tool_finished", "tool_failed"}:
            outcome = f"{tool} failed" if phase == "tool_failed" else tool
            self.recent.append(outcome)
            if self.console:
                self.update("Returning tool result")
            else:
                self.update(f"Tool {outcome}" if phase == "tool_failed" else f"Finished {outcome}")

    def summary(self):
        elapsed = monotonic() - self.started
        if self.tools:
            count = "1 tool call" if self.tools == 1 else f"{self.tools} tool calls"
            recent = ", ".join(self.recent)
            self.console.print(Text(f"  {elapsed:.1f}s  |  {count}  |  {recent}", style="dim"))
