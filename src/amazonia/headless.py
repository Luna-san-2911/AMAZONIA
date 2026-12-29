"""`amazonia run`: one Home user turn without a terminal, events as JSON lines on stdout.

It drives the same engine as the chat. It never approves or executes a proposal: a pending
proposal becomes a `proposal` event and the turn ends, because approval belongs to a surface
that can show the exact record (the trusted terminal, later an ACP client).

Exit codes: 0 done, 3 turn budget spent (checkpoint kept), 4 waiting for approval, 1 anything else.
"""
from __future__ import annotations

from .actions import Actions
from .chat_engine import ChatEngine
from .core_tools import create_tools
from .events import WARNING_TEXT, EventBus, JsonlSink, turn_warnings
from .storage import Blocked, ident

DONE, FAILED, BUDGET, WAITING = 0, 1, 3, 4


def read_prompt(prompt, stdin):
    """The prompt argument, or all of stdin for `-`; empty text is refused."""
    text = stdin.read() if prompt == "-" else prompt
    if not isinstance(text, str) or not text.strip():
        raise ValueError("Give a prompt, or - to read it from stdin")
    return text.strip()


def _settle(home, session, outcome, err):
    """The bookkeeping the terminal does after a reply, with messages on stderr, not stdout."""
    from .learning import acknowledge_session_guidance
    from .project_memory import acknowledge_session_brief, record_active_project_after_turn
    steps = (("project-focus", lambda: record_active_project_after_turn(
        home.store, session, outcome.reply["turn_events"])),
        ("memory-context", lambda: acknowledge_session_brief(home.store, session, outcome.memory_receipt)),
        ("behavioral-context", lambda: acknowledge_session_guidance(
            home.store, session, outcome.learning_receipt)))
    for name, step in steps:
        try:
            step()
        except (Blocked, OSError, ValueError, TypeError, KeyError):
            print(f"AMAZONIA: {name} receipt pending reconciliation.", file=err)


def run_turn(home, *, model, session, prompt, out, err):
    """Run one user turn and return the process exit code."""
    from .egin_runtime import EginSession, TurnBudgetExhausted, model_settings, verified_binary
    from .session_registry import open_interactive
    ident(session)
    if not model:
        print("Set AMAZONIA_MODEL to a configured provider:model, or use --model.", file=err)
        return FAILED
    model_settings(model)  # credential and route check only; nothing is printed
    verified_binary(home.store)
    with open_interactive(home.store, session, model) as egin_session:
        actions = Actions(home)
        home.active_model = model
        agent = EginSession(home.store, egin_session, model, "",
                            create_tools(home, actions, session), local_session=True)
        engine = ChatEngine(home, agent, actions, session)
        bus = EventBus(session, JsonlSink(out))
        try:
            outcome = engine.run_turn(prompt, bus)
        except TurnBudgetExhausted as exc:
            print(f"AMAZONIA: {exc}", file=err)
            return BUDGET
        except (Blocked, ValueError, KeyError, TypeError, OSError) as exc:
            print(f"AMAZONIA: {exc}", file=err)
            return FAILED
        except Exception as exc:  # noqa: BLE001 - keep the checkpoint; never retry an effect
            print(f"AMAZONIA: {type(exc).__name__}: {str(exc)[:1000]}", file=err)
            return FAILED
        _settle(home, session, outcome, err)
        for code in turn_warnings(outcome.reply):
            print(f"AMAZONIA: note: {WARNING_TEXT[code]}", file=err)
        if outcome.proposals:
            print(f"AMAZONIA: {len(outcome.proposals)} proposal(s) wait for approval in the trusted "
                  "terminal (amazonia chat --session " + session + ").", file=err)
            return WAITING
        return DONE
