"""Trusted local slash commands, handled before any input can reach the model."""
from __future__ import annotations

from .chat_display import _banner, render
from .chat_resume import _check_ssh, command as _resume
from .verification import verification_status


def _command(user, home, session, egin_session, terminal, actions, agent):
    """Handle trusted local commands before considering model input."""
    if user == "/help":
        terminal.line("/resume [id]                  Resume unfinished work: SSH check, model turn, coding task "
                      "or investigation")
        terminal.line("/resume-turn                  Alias: resume the model turn directly")
        terminal.line("/resume-code <id>             Alias: /resume <id> for an approved coding task")
        terminal.line("/resume-investigation <id>    Alias: /resume <id> for an approved investigation")
        terminal.line("/status                       Show model route, mode, context, approvals and cluster owners")
        terminal.line("/mode                         Show supervised mode or workspace autonomy")
        terminal.line("/mode autonomy                Turn on workspace autonomy (type autonomy to confirm)")
        terminal.line("/mode supervised              Turn off workspace autonomy")
        terminal.line("/mode inspect [off]           Explain the read grant for local inspection (writes nothing)")
        terminal.line("/auto                         Explain full-auto grants (made only with amazonia autonomy grant)")
        terminal.line("/monitor                      Show saved campaigns, model usage and action outcomes")
        terminal.line("/ssh-list                     List saved SSH profiles")
        terminal.line("/ssh-connect <alias>          Connect to a saved host")
        terminal.line("/ssh-disconnect <alias>       Disconnect from a host")
        terminal.line("/verification                 Show the saved SSH verification record")
        terminal.line("/work [proposal-id]           Show saved work or an exact action receipt")
        terminal.line("/hub-inbox                    Review a queued Hub message")
        terminal.line("pending                       Show pending proposals")
        terminal.line("details <id>                  Show exact proposal parameters")
        terminal.line("approve <id> / reject <id>    Review or reject a proposal")
        terminal.line("yes                           Review the only pending proposal")
        terminal.line("exit                          Close chat")
        return True
    if user == "/status":
        _banner(home, terminal, model=getattr(agent, "selection", None) or getattr(home, "active_model", None),
                session=session, egin_session=egin_session)
        return True
    if user == "/auto" or user.startswith("/auto "):
        # Explains only: grants are installed by `amazonia autonomy grant` in a terminal.
        from .class_grants import EXPLAIN
        for row in EXPLAIN:
            terminal.line(row)
        return True
    if user == "/mode" or user.startswith("/mode "):
        # Operator-typed only: Hub texts go to the model path, never to this parser.
        from .workspace_mode import command
        return command(user, home.store, getattr(agent, "selection", None)
                       or getattr(home, "active_model", None), terminal, session=session)
    if user == "/monitor":
        from .session_registry import list_sessions
        from .supervision import campaigns, outcomes, session_metrics
        rows = sorted((r for r in home.store.items("proposals") if r["session"] == session),
                      key=lambda r: r["created_at"], reverse=True)
        terminal.monitor(session_metrics(home.store, list_sessions(home.store, session)[0]),
                         campaigns(home.store), outcomes(rows))
        return True
    if user == "/verification":
        saved_check = verification_status(home, session)
        if saved_check:
            terminal.json(render(saved_check))
        else:
            terminal.line("No SSH verification recorded in this session.", style="dim")
        return True
    if user == "/work":
        checkpoint = home.store.get("egin_sessions", egin_session, {})
        terminal.json(render({
            "active_project": home.store.get("session_focus", session, {}).get("project"),
            "model_turn": ("needs_reconciliation" if checkpoint.get("inflight")
                           else checkpoint.get("status", "not_started")),
            "task": checkpoint.get("task"), "context": checkpoint.get("context_usage"),
            "model_recovery": checkpoint.get("last_recovery"),
            "actions": actions.recent(session),
            "ssh_verification": verification_status(home, session),
        }))
        return True
    if user.startswith("/work "):
        terminal.json(render(actions.receipt(user.split(maxsplit=1)[1], session)))
        return True
    if user.startswith("/resume"):
        # /resume and its aliases; see chat_resume for the kinds and their precedence.
        return _resume(user, home, session, egin_session, terminal, actions, agent)
    # No model calls for status inventory or approval decisions.
    if user == "/ssh-list":
        terminal.json(render(home.ssh_sessions.inventory()))
        return True
    if user == "/ssh-connect":
        print("Use /ssh-connect <alias>. Run /ssh-list to see saved aliases.")
        return True
    if user.startswith("/ssh-connect "):
        _check_ssh(home, session, user.split(maxsplit=1)[1], terminal)
        return True
    if user.startswith("/ssh-disconnect "):
        home.ssh_sessions.disconnect(user.split(maxsplit=1)[1])
        print("SSH session closed. Submitted jobs continue remotely.")
        return True
    return False
