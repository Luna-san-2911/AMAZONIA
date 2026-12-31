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
    """An optional index receipt failure never discards a completed Egin response."""
    from .note_session import acknowledge
    try:
        acknowledge(home.store, session, receipt)
    except (Blocked, OSError, ValueError):
        print("AMAZONIA: note-index receipt pending reconciliation.")


PENDING_SHOWN_AFTER_TURN = 3


def _display_proposals(terminal, pending, *, limit=None):
    """Print pending proposals; with `limit`, only the newest ones and a pointer to `pending`."""
    from .presentation import describe
    if not pending:
        return
    hidden = 0
    if limit is not None and len(pending) > limit:
        newest = sorted(pending, key=lambda rec: rec.get("created_at") or 0, reverse=True)[:limit]
        hidden = len(pending) - limit
        pending = [rec for rec in pending if rec in newest]
    terminal.line()
    terminal.line("Pending approval" + (f" ({len(pending) + hidden} waiting)" if hidden else ""),
                  style="bold yellow")
    for rec in pending:
        terminal.line(describe(rec, brief=True))
        if rec.get("archived_chat"):
            terminal.line(f"  from archived chat {rec['archived_chat']}: approve it only with approve <id>; "
                          "no model follow-up after it runs", style="yellow")
    if hidden:
        terminal.line(f"Showing the newest {len(pending)}; {hidden} older not shown. "
                      "Type pending to list all.", style="dim")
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
    task = reply.get("task", {})
    if task.get("cut_tool_calls_dispatched"):
        effect = ("It may have changed something: check /work and its result before relying on this answer."
                  if task.get("cut_unsafe_dispatch") else "Its result may not match what was intended.")
        terminal.line("Note: a tool call cut off at the model's output limit still ran ("
                      + ", ".join(task["cut_tool_calls_dispatched"]) + "); this turn is not complete. " + effect,
                      style="yellow")
    if task.get("phase") == "blocked" and not task.get("cut_unsafe_dispatch"):
        terminal.line("The last tool failed. Check /work before relying on this answer.", style="yellow")
    if reply.get("task", {}).get("reply_after_failed_execution"):
        terminal.line("Note: the last execution in this turn failed; the reply may overstate success.",
                      style="yellow")
    if reply.get("task", {}).get("reply_truncated"):
        terminal.line("Note: the reply was cut off at the model's output limit; it is incomplete. "
                      "Ask to continue or narrow the request.", style="yellow")
    terminal.reply(reply["text"])
    for text in getattr(home, "note_lines", {}).pop(session, []):
        terminal.line(text, style="dim")
    from .run_facts import turn_lines
    try:  # receipts of this user turn's code_tasks, read from records and Git; never model input
        for text in turn_lines(home.store, session):
            terminal.line(text, style="dim")
    except (Blocked, OSError, ValueError, TypeError):
        terminal.line("AMAZONIA: the receipts of this turn could not be read; check /work.", style="yellow")
    _display_proposals(terminal, actions.pending(session), limit=PENDING_SHOWN_AFTER_TURN)
