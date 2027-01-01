"""Trusted local slash commands, handled before any input can reach the model."""
from __future__ import annotations

from .chat_display import _banner, render
from .chat_resume import _ask, _check_ssh, _interactive, command as _resume
from .verification import verification_status

# `/continue N [HOURS]` limits for this chat process only: typed at the terminal, never stored.
PROCESS_LIMITS = {}
DEFAULT_HOURS = 1.0


def active_limits(home, session):
    """This process's /continue limits for the session, else the terminal-set default, else None."""
    from .autonomy import default_limits
    return PROCESS_LIMITS.get(session) or default_limits(home.store, session)


def continue_exhausted(home, session, agent, actions, terminal, limits, *, steps_per_slice=None, bus=None):
    """Continue the exhausted turn slice by slice within `limits`; show one dim line per slice.

    Returns the reply (also displayed) or None with the reason and the terminal command printed.
    """
    from . import auto_continue
    from .chat_display import _acknowledge_behavior, _display_turn
    from .continuation_view import STEPS_PER_SLICE
    from .events import EventBus, MultiSink, TerminalSink, turn_warnings
    from .note_session import resumed_receipt
    steps = steps_per_slice or STEPS_PER_SLICE
    model = getattr(agent, "selection", None) or getattr(home, "active_model", None)
    with terminal.activity("Continuing the turn") as progress:
        if bus is None:
            from .context_window import compaction_count
            internal_session = getattr(agent, "session", session)
            project = getattr(agent, "context_project", "")
            legacy_focus = getattr(agent, "legacy_focus", "")
            baseline = compaction_count(home.store, internal_session, project, legacy_focus)
            bus = EventBus(session, TerminalSink(progress), compactions=baseline)
            bus.emit("turn_started", text="Continue unfinished turn")
            bus.emit("slice_ended", reason="budget")
        else:
            bus.sink = MultiSink(bus.sink, TerminalSink(progress))
        try:
            reply, reason, _ = auto_continue.continue_turn(
                agent, limits, store=home.store, session=session, model=model, bus=bus,
                steps_per_slice=steps,
                announce=lambda k, n: terminal.line(f"Continuing (slice {k} of {n})...", style="dim"))
        except (OSError, KeyError, TypeError, ValueError) as failure:
            from .events import GrammarError
            if isinstance(failure, GrammarError):
                raise
            terminal.line(f"AMAZONIA: {type(failure).__name__}: {failure}", style="yellow")
            bus.emit("turn_finished", text="", stop="blocked", warnings=[])
            return None
    if reply is not None:
        bus.emit("turn_finished", text=reply.get("text", ""), stop="end_turn", warnings=turn_warnings(reply))
        _display_turn(home, session, reply, getattr(agent, "_memory_receipt", None), actions, terminal)
        _acknowledge_behavior(home, session, resumed_receipt(home.store, getattr(agent, "session", None)))
        return reply
    note = auto_continue.stop_text(reason, home.store, model, limits, steps)
    terminal.line(f"Continuation stopped ({reason}). {note}".strip(), style="yellow")
    stop = {"blocked": "blocked", "pending_proposal": "waiting_approval"}.get(reason, "budget")
    bus.emit("turn_finished", text="", stop=stop, warnings=[])
    return None


def _continue_command(user, home, session, agent, actions, terminal):
    """`/continue N [HOURS]`: typed here, so trusted; the limits last for this process only."""
    from .autonomy import ContinuationLimits
    from .tool_errors import ArgumentError
    parts = user.split()[1:]
    try:
        if not 1 <= len(parts) <= 2:
            raise ValueError
        limits = ContinuationLimits(int(parts[0]), float(parts[1]) if len(parts) == 2 else DEFAULT_HOURS)
    except ArgumentError as exc:
        terminal.line(f"Refused: {exc}", style="yellow")
        return
    except ValueError:
        terminal.line("Use /continue N [HOURS], for example /continue 5 2 (N slices, at most HOURS hours).",
                      style="yellow")
        return
    PROCESS_LIMITS[session] = limits
    continue_exhausted(home, session, agent, actions, terminal, limits)


def _command(user, home, session, egin_session, terminal, actions, agent):
    """Handle trusted local commands before considering model input."""
    if user == "/help":
        terminal.line("/resume [id]                  Resume unfinished work: SSH check, model turn, coding task "
                      "or investigation")
        terminal.line("/resume-turn                  Alias: resume the model turn directly")
        terminal.line("/resume-code <id>             Alias: /resume <id> for an approved coding task")
        terminal.line("/resume-investigation <id>    Alias: /resume <id> for an approved investigation")
        terminal.line("/continue N [HOURS]           Continue the unfinished turn now for up to N slices "
                      "(this chat only)")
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
        terminal.line("/memory [show|forget|undo]     List or show notes; forget and undo need terminal confirmation")
        terminal.line("/hub-inbox                    Review a queued Hub message")
        terminal.line("pending                       Show pending proposals")
        terminal.line("details <id>                  Show exact proposal parameters")
        terminal.line("approve <id> / reject <id>    Review or reject a proposal")
        terminal.line("yes                           Review the only pending proposal")
        terminal.line("exit                          Close chat")
        return True
    if user == "/memory" or user.startswith("/memory "):
        return _memory_command(user, home, session, terminal)
    if user == "/continue" or user.startswith("/continue "):
        _continue_command(user, home, session, agent, actions, terminal)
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


def _memory_command(user, home, session, terminal):
    """Handle operator-typed note inventory and revision-checked local edits."""
    from . import notes
    from .note_archive import read_archived
    from .storage import Blocked
    parts = user.split()
    focus = home.store.get("session_focus", session, {}).get("project", "")
    try:
        if len(parts) == 1:
            for project, label in (("", "Shared"), (focus, "Project")):
                if label == "Project" and not project:
                    continue
                rows = notes.read_all(home.vault, project)
                terminal.line(f"{label} notes in {notes.folder(project)} (edit the files with any editor):")
                if not rows:
                    terminal.line("  (none)", style="dim")
                for row in rows:
                    terminal.line(f"  {row['name']} ({row['type']}): {row['description']}")
                if rows.unreadable:
                    terminal.line("  unreadable: " + ", ".join(rows.unreadable), style="yellow")
            return True
        if len(parts) != 3 or parts[1] not in {"show", "forget", "undo"}:
            terminal.line("Use /memory, /memory show <name>, /memory forget <name>, or /memory undo <name>.",
                          style="yellow")
            return True
        command, target = parts[1], parts[2]
        explicit = "/" in target
        if explicit:
            scope, name = target.split("/", 1)
            if scope == "shared":
                projects = [""]
            elif scope == "project" and focus:
                projects = [focus]
            else:
                terminal.line("Use shared/<name> or project/<name> with a focused project.", style="yellow")
                return True
        else:
            name, projects = target, [""] + ([focus] if focus else [])
        matches = [(project, row) for project in projects for row in notes.read_all(home.vault, project)
                   if row["name"] == name]
        if command == "undo":
            live_projects = {project for project, _row in matches}
            matches.extend((project, archived) for project in projects if project not in live_projects
                           if (archived := read_archived(home.vault, project, name)) is not None)
        if len(matches) > 1:
            terminal.line(f"Name is present in both folders; use project/{name} or shared/{name}.", style="yellow")
            return True
        if not matches:
            terminal.line(f"No readable note named {name}.", style="yellow")
            return True
        project, row = matches[0]
        if command == "show":
            terminal.line(f"{row['name']} ({row['type']}, {'shared' if not project else project})")
            terminal.line(row["description"])
            terminal.line(row["text"])
            terminal.line(f"Revision: {row['revision']}  Path: {notes.folder(project) / (name + '.md')}", style="dim")
            return True
        if not _interactive():
            terminal.line("Refused: note changes require the trusted terminal.", style="yellow")
            return True
        scope_label = f"project/{name} ({project})" if project else f"shared/{name}"
        answer = _ask(f"{command.title()} note {scope_label} at revision {row['revision']}? [y/N] ")
        if answer != "y":
            terminal.line("Cancelled.", style="dim")
            return True
        result = notes.apply(home.vault, {"project": project, "operation": command,
                                          "name": name, "revision": row["revision"]})
        terminal.line(result["line"], style="dim")
    except (Blocked, OSError, ValueError, KeyError) as exc:
        terminal.line(f"AMAZONIA: {exc}", style="yellow")
    return True
