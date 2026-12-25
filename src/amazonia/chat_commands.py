"""Trusted local slash commands, handled before any input can reach the model."""
from __future__ import annotations

from .chat_display import _banner, _display_turn, render
from .verification import describe_ssh_verification, verification_status, verify_ssh


def _check_ssh(home, session, alias, terminal, *, resume=False):
    def progress(stage, alias):
        if stage == "connection":
            terminal.line(f"Connecting to SSH profile {alias}...", style="dim")
        else:
            terminal.line("SSH authenticated. Checking pinned Remote readiness...", style="dim")

    receipt = verify_ssh(home, session, alias, resume=resume, progress=progress)
    for line in describe_ssh_verification(receipt):
        terminal.line(line)


def _command(user, home, session, egin_session, terminal, actions, agent):
    """Handle trusted local commands before considering model input."""
    if user == "/help":
        terminal.line("/status                       Show model route, mode, context, approvals and cluster owners")
        terminal.line("/mode                         Show supervised mode or workspace autonomy")
        terminal.line("/mode autonomy                Turn on workspace autonomy (type autonomy to confirm)")
        terminal.line("/mode supervised              Turn off workspace autonomy")
        terminal.line("/monitor                      Show saved campaigns, model usage and action outcomes")
        terminal.line("/ssh-list                     List saved SSH profiles")
        terminal.line("/ssh-connect <alias>          Connect to a saved host")
        terminal.line("/ssh-disconnect <alias>       Disconnect from a host")
        terminal.line("/resume                       Resume a saved SSH check or model turn")
        terminal.line("/resume-turn                  Resume the model checkpoint directly")
        terminal.line("/verification                 Show the saved SSH verification record")
        terminal.line("/work [proposal-id]           Show saved work or an exact action receipt")
        terminal.line("/resume-code <id>             Recover an approved coding checkpoint")
        terminal.line("/resume-investigation <id>    Continue an approved worker batch")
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
    if user == "/mode" or user.startswith("/mode "):
        # Operator-typed only: Hub texts go to the model path, never to this parser.
        from .workspace_mode import command
        return command(user, home.store, getattr(agent, "selection", None)
                       or getattr(home, "active_model", None), terminal)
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
    if user.startswith("/resume-code "):
        with terminal.activity("Recovering approved code verification"):
            result = actions.resume_code(user.split(maxsplit=1)[1], session)
        terminal.json(render(result))
        return True
    if user.startswith("/resume-investigation "):
        with terminal.activity("Resuming approved investigations"):
            result = actions.resume_investigation(user.split(maxsplit=1)[1], session)
        terminal.json(render(result))
        return True
    if user in {"/resume", "/resume-turn"}:
        saved_check = verification_status(home, session)
        if user == "/resume" and saved_check and saved_check["status"] in {"blocked", "running"}:
            _check_ssh(home, session, saved_check["alias"], terminal, resume=True)
            return True
        with terminal.activity("Loading the turn checkpoint") as progress:
            reply = agent.turn(None, renew_exhausted=True, progress=progress)
        _display_turn(home, session, reply, None, actions, terminal)
        return True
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
