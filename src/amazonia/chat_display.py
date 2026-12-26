"""Trusted terminal presentation of chat turns, receipts and pending proposals."""
from __future__ import annotations

import json

from .storage import Blocked


def render(value):
    return json.dumps(value, indent=2, ensure_ascii=False, default=str)


def _banner(home, terminal, *, model, session, egin_session=None):
    """Terminal-only status from the local store; see chat_banner."""
    from .chat_banner import lines
    for text, style in lines(home.store, model=model, session=session, egin_session=egin_session):
        terminal.line(text, style=style)


def _acknowledge_behavior(home, session, receipt):
    """Optional learning index failure never discards a completed Egin response."""
    from .learning import acknowledge_session_guidance
    try:
        acknowledge_session_guidance(home.store, session, receipt)
    except (Blocked, OSError, ValueError):
        print("AMAZONIA: behavioral-context receipt pending reconciliation.")


def _display_proposals(terminal, pending):
    from .presentation import describe
    if not pending:
        return
    terminal.line()
    terminal.line("Pending approval", style="bold yellow")
    for rec in pending:
        terminal.line(describe(rec, brief=True))
    terminal.line("details <id>   approve <id>   reject <id>", style="dim")


def _display_turn(home, session, reply, memory_receipt, actions, terminal):
    from .project_memory import record_active_project_after_turn, acknowledge_session_brief
    try:
        record_active_project_after_turn(home.store, session, reply["turn_events"])
    except (Blocked, OSError, ValueError, TypeError):
        print("AMAZONIA: project-focus receipt pending reconciliation.")
    try:
        acknowledge_session_brief(home.store, session, memory_receipt)
    except (Blocked, OSError, ValueError):
        print("AMAZONIA: memory-context receipt pending reconciliation.")
    if reply.get("task", {}).get("phase") == "blocked":
        terminal.line("The last tool failed. Check /work before relying on this answer.", style="yellow")
    if reply.get("task", {}).get("reply_after_failed_execution"):
        terminal.line("Note: the last execution in this turn failed; the reply may overstate success.",
                      style="yellow")
    terminal.reply(reply["text"])
    _display_proposals(terminal, actions.pending(session))
