"""Single Egin-powered conversational leader and trusted terminal."""
from __future__ import annotations
import sys
from .actions import Actions
from .auto_continue import route_status
from .chat_approvals import _pick_up, _review_input
from .chat_display import _acknowledge_behavior, _banner, _display_turn
from .chat_engine import ChatEngine, prepare_prompt
from .chat_steering import _hub_inbox, _steering_review
from .chat_terminal import ChatTerminal
from .core_tools import create_tools
from .egin_runtime import TurnBudgetExhausted
from .events import EventBus, TerminalSink
from .storage import Blocked, ident
from .verification import verification_status
from .chat_commands import _command, active_limits, continue_exhausted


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
    """The terminal's prompt preparation; the shared logic lives in chat_engine."""
    return prepare_prompt(home, agent, session, user, verification=verification_status)


def _pick_up_quietly(engine, home, session, actions, terminal):
    """Pick up terminal approvals; a failure is shown and never ends the chat."""
    try:
        _pick_up(engine, home, session, actions, terminal)
    except (Blocked, ValueError, KeyError, TypeError, OSError) as exc:
        terminal.line(f"AMAZONIA: {exc}", style="yellow")


def _budget_spent(home, session, agent, actions, terminal, exc, *, bus=None):
    """A turn spent its budget: continue by itself within the terminal-set limits, else say how."""
    from .auto_continue import allowed
    limits = active_limits(home, session)
    note = ""
    open_slice = bus is not None and bus.grammar.state == "sliced"
    if limits is not None and (open_slice or bus is None):
        model = getattr(agent, "selection", None) or home.active_model
        continue_exhausted(home, session, agent, actions, terminal, limits, bus=bus)
        return
    from .candidate_guard import clear_live_context
    clear_live_context(agent)
    if open_slice:
        bus.emit("turn_finished", text="", stop="budget", warnings=[])
    if limits is not None:
        model = getattr(agent, "selection", None) or home.active_model
        _, note = allowed(home.store, model, limits)
        note = " " + note
    terminal.line(f"AMAZONIA: {exc}; or type /continue N [HOURS] to let it go on by itself.{note}", style="yellow")


def _will_continue(home, session, agent):
    """Whether the engine should leave this exhausted turn open for terminal continuation."""
    from .auto_continue import allowed
    limits = active_limits(home, session)
    if limits is None:
        return False
    model = getattr(agent, "selection", None) or home.active_model
    return allowed(home.store, model, limits)[0]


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
    tools = create_tools(home, actions, session, route_status=route_status(home.store, model))
    agent = EginSession(home.store, egin_session, model, "", tools, local_session=True,
                        review_steering=_steering_review(home.store, session, terminal))
    engine = ChatEngine(home, agent, actions, session, prepare=lambda *a: _prepare_prompt(*a))
    _banner(home, terminal, model=model, session=session, egin_session=egin_session)
    while True:
        _pick_up_quietly(engine, home, session, actions, terminal)
        bus = None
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
            _pick_up_quietly(engine, home, session, actions, terminal)
            with terminal.activity("Preparing conversation context") as progress:
                bus = EventBus(session, TerminalSink(progress))
                outcome = engine.run_turn(user, bus, steering_id=steering_id,
                                          budget_continues=lambda: _will_continue(home, session, agent))
            reply, memory_receipt, notes_receipt = outcome.reply, outcome.memory_receipt, outcome.notes_receipt
            _acknowledge_behavior(home, session, notes_receipt)
            _display_turn(home, session, reply, memory_receipt, actions, terminal)
        except TurnBudgetExhausted as exc:
            _budget_spent(home, session, agent, actions, terminal, exc, bus=bus)
        except (EOFError, KeyboardInterrupt):
            terminal.line("Chat interrupted.")
            return 130
        except (Blocked, ValueError, KeyError, TypeError, OSError) as exc:
            terminal.line(f"AMAZONIA: {exc}", style="yellow")
        except Exception as exc:
            # Keep persistent conversation and work; never retry an
            # external side effect because a provider raised an exception.
            terminal.line(f"AMAZONIA: {type(exc).__name__}: {str(exc)[:1000]}", style="yellow")
