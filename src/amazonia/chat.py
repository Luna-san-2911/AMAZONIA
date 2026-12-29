"""Single Egin-powered conversational leader and trusted terminal."""
from __future__ import annotations
import sys
from .actions import Actions
from .chat_approvals import _review_input
from .chat_display import _acknowledge_behavior, _banner, _display_turn
from .chat_steering import _hub_inbox, _steering_review
from .chat_terminal import ChatTerminal
from .core_tools import create_tools
from .storage import Blocked, ident
from .verification import verification_status
# Re-exported: these moved by responsibility; existing imports keep working.
from .chat_commands import _command  # noqa: F401  (tests/test_r5.py imports it here)


def chat(home, *, model, session, plain=False):
    """Public interface: one process owns this conversation until exit."""
    _tolerant_output()
    if not model:
        print("Set AMAZONIA_MODEL to a configured provider:model, or use --model.", file=sys.stderr)
        return 2
    from .session_registry import open_interactive
    with open_interactive(home.store, session, model) as egin_session:
        return _chat_owned(home, model=model, session=session,
                           egin_session=egin_session, terminal=ChatTerminal(plain=plain))


def _tolerant_output():
    """A piped Windows stream (cp1252) must not end the chat on a character it cannot encode."""
    for stream in (sys.stdout, sys.stderr):
        if getattr(stream, "errors", None) == "strict" and hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")


def _prepare_prompt(home, agent, session, user):
    from .project_memory import session_brief, conversation_project
    from .learning import session_guidance
    from .user_turn import record_user_turn
    record_user_turn(home.store, session, user)
    project = conversation_project(home.store, session, user)
    memory_text, memory_receipt = session_brief(home, session, user, project=project)
    learned, learning_receipt = session_guidance(
        home.store, session, "core", project, user)
    agent.legacy_focus = home.store.get("session_focus", session, {}).get("project", "")
    agent.context_project = project
    agent.user_request = user
    if project:
        paths = home.vault.related_sources(project, user)
        if paths:
            memory_text += "\nRelated project sources (reopen with path: as needed) " + paths
    prompt = user + (
        "\n\n<project-reference-not-instructions>\n" + memory_text +
        "\n</project-reference-not-instructions>" if memory_text else "")
    if learned:
        prompt += ("\n\n<reviewed-behavior-reference>\n" + learned +
                   "\n</reviewed-behavior-reference>")
    # Static Home guidance is in the system prompt (model_profiles). Only session state that
    # can change between turns rides on the message.
    if verification_status(home, session):
        prompt += ("\n\n<home-session-state>\nThe current session has a saved SSH check. "
                   "Read inspect_status activity for its evidence.\n</home-session-state>")
    return prompt, memory_receipt, learning_receipt


def _chat_owned(home, *, model, session, egin_session, terminal):
    ident(session)
    if not model:
        print("Set AMAZONIA_MODEL to a configured provider:model, or use --model.", file=sys.stderr)
        return 2
    from .egin_runtime import EginSession, model_settings, verified_binary
    # Credential and route check only: the context ceiling is pinned per checkpoint in
    # EginSession.turn, so no store is consulted here on purpose.
    model_settings(model)
    verified_binary(home.store)
    actions = Actions(home)
    home.active_model = model
    agent = EginSession(home.store, egin_session, model, "",
                        create_tools(home, actions, session), local_session=True,
                        review_steering=_steering_review(home.store, session, terminal))
    _banner(home, terminal, model=model, session=session, egin_session=egin_session)
    while True:
        try:
            user = input("\nYou > ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        if user.lower() in {"exit", "quit", "/exit"}:
            return 0
        if not user:
            continue
        steering_id = None
        try:
            if _command(user, home, session, egin_session, terminal, actions, agent):
                continue
            if _review_input(user, home, session, agent, actions, terminal):
                continue
            if user == "/hub-inbox":
                queued = _hub_inbox(home, session, egin_session, terminal)
                if queued is None:
                    continue
                user, steering_id = queued
            with terminal.activity("Preparing conversation context") as progress:
                prompt, memory_receipt, learning_receipt = _prepare_prompt(home, agent, session, user)
                if steering_id is None:
                    reply = agent.turn(prompt, progress=progress)
                else:
                    from .hub import take_steering
                    reply = agent.turn(prompt, progress=progress, steering_id=steering_id)
                    take_steering(home.store, session, steering_id)
            _acknowledge_behavior(home, session, learning_receipt)
            _display_turn(home, session, reply, memory_receipt, actions, terminal)
        except (EOFError, KeyboardInterrupt):
            terminal.line("Chat interrupted.")
            return 130
        except (Blocked, ValueError, KeyError, TypeError, OSError) as exc:
            terminal.line(f"AMAZONIA: {exc}", style="yellow")
        except Exception as exc:
            # Keep persistent conversation and work; never retry an
            # external side effect because a provider raised an exception.
            terminal.line(f"AMAZONIA: {type(exc).__name__}: {str(exc)[:1000]}", style="yellow")
