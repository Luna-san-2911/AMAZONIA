"""Terminal-only workspace mode: explain, grant and revoke offline workspace autonomy.

Guided setup and the chat /mode command share this module. Both install the grant with
autonomy.set_workspace, the function behind `amazonia autonomy grant`, so the record and
its digest are identical. Only the operator typing the word "autonomy" at an interactive
terminal grants: a typed-ahead "y" cannot. Nothing here reaches the model, its prompt or
tool specs, and a Hub message never reaches the /mode command.
"""
from __future__ import annotations

import sys

from . import autonomy
from .banner_text import printable, rows, section, state_flag
from .chat_banner import mode
from .covered_routes import free_route
from .storage import Blocked

CONFIRM_WORD = "autonomy"
GRANT_QUESTION = ("Type autonomy to turn on workspace autonomy for the offline Docker sandbox, "
                  "or press Enter to keep supervised mode")
USAGE = "Use /mode, /mode autonomy, /mode supervised, /mode inspect or /mode inspect off."
INSPECT_QUESTION = ("Type inspect to let the model read files under registered project roots without "
                    "asking each time (deny-list applies), or press Enter to keep asking")


def mode_rows(store, model) -> list[str]:
    """The chat banner's Mode row, with the limits from autonomy.py."""
    return [printable(row) for row in rows("Mode", section(mode, store, model))]


def current(store) -> str:
    """workspace, supervised or invalid."""
    try:
        return "workspace" if autonomy.workspace_grant(store) else "supervised"
    except Blocked:
        return "invalid"


def explain(store, model) -> list[str]:
    route = ["This route is free and runs on this computer."] if model and free_route(model) else []
    return ["Supervised mode (default): a few short experiments and repairs per approved coding task.",
            "Workspace autonomy: more and longer experiments and repairs. It stops early when an",
            "independent check fails with identical output twice in a row.",
            "Experiments run only in the offline Docker sandbox (no network); approved tests run",
            "there or in your configured test wrapper. The sandbox is free.",
            "Autonomy does not change the approvals for coding tasks, cluster jobs, research data",
            "access or publication. Model calls on a paid route still cost.",
            *route, *mode_rows(store, model)]


def confirmed(question=GRANT_QUESTION) -> bool:
    """One typed answer at the terminal; only the word autonomy confirms, end of input declines."""
    try:
        answer = input(question + ": ")
    except EOFError:
        return False
    return answer.strip().lower() == CONFIRM_WORD


def grant(store, model, say=print, confirm=confirmed) -> bool:
    """Explain, then install the grant only when the operator types the confirmation word."""
    for line in explain(store, model):
        say(line)
    if confirm() is not True:
        say("Workspace autonomy not granted; supervised mode stays.")
        return False
    autonomy.set_workspace(store, True)
    say("Workspace autonomy granted. Turn it off with /mode supervised or amazonia autonomy revoke"
        + state_flag(store) + ".")
    return True


def command(user, store, model, terminal, session="") -> bool:
    """Handle /mode typed at the trusted chat prompt; return False for any other input."""
    if user != "/mode" and not user.startswith("/mode "):
        return False
    choice = user[len("/mode"):].strip()
    if choice in {"inspect", "inspect off"}:
        return _inspect(choice == "inspect", store, terminal, session)
    if choice == "autonomy" and current(store) != "workspace":
        if not sys.stdin.isatty():
            raise Blocked("Change workspace autonomy from your own interactive terminal")
        if not grant(store, model, say=terminal.line):
            return True
    elif choice == "autonomy":
        terminal.line("Workspace autonomy is already on.")
    elif choice == "supervised":
        autonomy.set_workspace(store, False)
        terminal.line("Supervised mode: workspace autonomy is off.")
    elif choice:
        terminal.line(USAGE)
        return True
    for row in mode_rows(store, model):
        terminal.line(row)
    if not choice:
        terminal.line("/mode autonomy turns workspace autonomy on after you type autonomy; "
                      "/mode supervised turns it off.")
    return True


def _inspect(enabled, store, terminal, session) -> bool:
    """/mode inspect: the only way to install the local inspection grant; Enter declines."""
    if enabled:
        if not sys.stdin.isatty():
            raise Blocked("Grant local inspection from your own interactive terminal")
        try:
            answer = input(INSPECT_QUESTION + ": ")
        except EOFError:
            answer = ""
        if answer.strip().lower() != "inspect":
            terminal.line("Local inspection not granted; each inspect_local still needs your approval.")
            return True
    autonomy.set_local_inspection(store, enabled, session)
    terminal.line("Local inspection " + ("granted for 30 days: inspect_local runs without a y/N. "
                                         "Turn it off with /mode inspect off." if enabled else
                                         "off: each inspect_local needs your approval."))
    return True
