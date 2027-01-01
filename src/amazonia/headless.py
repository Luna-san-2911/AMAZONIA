"""`amazonia run`: one Home user turn without a terminal, events as JSON lines on stdout.

It drives the same engine as the chat. It never approves or executes a proposal: a pending
proposal becomes a `proposal` event and the turn ends, because approval belongs to a surface
that can show the exact record (the trusted terminal, later an ACP client).

Exit codes: 0 done, 3 turn budget spent (checkpoint kept), 4 waiting for approval, 1 anything else.
"""
from __future__ import annotations

import time

from .actions import Actions
from .auto_continue import route_status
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


def _settle(home, session, outcome, err, *, display_notes=True):
    """The bookkeeping the terminal does after a reply, with messages on stderr, not stdout."""
    from .note_session import acknowledge
    from .project_memory import acknowledge_session_brief, record_active_project_after_turn
    steps = (("project-focus", lambda: record_active_project_after_turn(
        home.store, session, outcome.reply["turn_events"])),
        ("memory-context", lambda: acknowledge_session_brief(home.store, session, outcome.memory_receipt)),
        ("note-index", lambda: acknowledge(home.store, session, outcome.notes_receipt)))
    for name, step in steps:
        try:
            step()
        except (Blocked, OSError, ValueError, TypeError, KeyError):
            print(f"AMAZONIA: {name} receipt pending reconciliation.", file=err)
    if display_notes:
        for text in getattr(home, "note_lines", {}).pop(session, []):
            print(text, file=err)


def _show_manual_notes(engine, err):
    """Display externally approved note receipts once without claiming their model follow-ups."""
    from .note_session import saved_line
    store, session = engine.home.store, engine.session
    try:
        for record in engine.pickable():
            if record["action"] != "remember" or record["status"] != "completed":
                continue
            key = record["id"]
            if store.get("note_line_deliveries", key) is not None:
                continue
            if line := saved_line(engine.actions.receipt(key, session)):
                store.put("note_line_deliveries", key, {"session": session})
                print(line, file=err)
    except (Blocked, OSError, KeyError, ValueError, TypeError):
        print("AMAZONIA: manual note receipt display pending reconciliation.", file=err)


def run_turn(home, *, model, session, prompt, out, err, continue_slices=None, continue_hours=None):
    """Run one user turn and return the process exit code.

    `continue_slices` (with `continue_hours`) lets a spent budget go on by itself; the default is
    the terminal-set limits of `amazonia autonomy continue`, else none. Exit codes are unchanged.
    """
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
        tools = create_tools(home, actions, session, route_status=route_status(home.store, model))
        agent = EginSession(home.store, egin_session, model, "", tools, local_session=True)
        engine = ChatEngine(home, agent, actions, session)
        bus = EventBus(session, JsonlSink(out))
        started = time.time()
        try:
            outcome = engine.run_turn(prompt, bus, budget_continues=lambda: _will_continue(
                home, session, model, continue_slices, continue_hours))
        except TurnBudgetExhausted as exc:
            outcome = _continued(engine, home, agent, session, model, bus, exc, err,
                                 continue_slices, continue_hours, started)
        except (Blocked, ValueError, KeyError, TypeError, OSError) as exc:
            print(f"AMAZONIA: {exc}", file=err)
            return FAILED
        except Exception as exc:  # noqa: BLE001 - keep the checkpoint; never retry an effect
            print(f"AMAZONIA: {type(exc).__name__}: {str(exc)[:1000]}", file=err)
            return FAILED
        if isinstance(outcome, int):
            return outcome
        _settle(home, session, outcome, err)
        _show_manual_notes(engine, err)
        for code in turn_warnings(outcome.reply):
            print(f"AMAZONIA: note: {WARNING_TEXT[code]}", file=err)
        if outcome.proposals:
            print(f"AMAZONIA: {len(outcome.proposals)} proposal(s) wait for approval in the trusted "
                  "terminal (amazonia chat --session " + session + ").", file=err)
            return WAITING
        return DONE


def _limits(home, session, slices, hours):
    """The continuation limits of this run: the flags, else the terminal-set defaults, else None."""
    from .autonomy import ContinuationLimits, default_limits
    limits = default_limits(home.store, session)
    if slices is not None:
        limits = ContinuationLimits(slices, hours if hours is not None else (limits.hours if limits else 1.0))
    return limits


def _will_continue(home, session, model, slices, hours):
    """True when a spent budget goes on by itself, so the first slice does not end the turn."""
    from .auto_continue import allowed
    limits = _limits(home, session, slices, hours)
    return limits is not None and allowed(home.store, model, limits)[0]


def _continued(engine, home, agent, session, model, bus, exc, err, slices, hours, started):
    """Continue a spent turn: a TurnOutcome when it finished, else the exit code to return."""
    from .auto_continue import allowed, continue_turn, stop_text
    from .chat_engine import TurnOutcome
    if bus.grammar.state != "sliced":
        limits = _limits(home, session, slices, hours)
        note = allowed(home.store, model, limits)[1] if limits is not None else ""
        print(f"AMAZONIA: {exc}" + (f". {note}" if note else ""), file=err)
        return BUDGET
    limits = _limits(home, session, slices, hours)
    if limits is None:
        print(f"AMAZONIA: {exc}", file=err)
        bus.emit("turn_finished", text="", stop="budget", warnings=[])
        return BUDGET
    try:
        reply, reason, _ = continue_turn(agent, limits, store=home.store, session=session, model=model, bus=bus)
    except (OSError, KeyError, TypeError, ValueError) as failure:
        from .events import GrammarError
        if isinstance(failure, GrammarError):
            raise
        print(f"AMAZONIA: {type(failure).__name__}: {failure}", file=err)
        bus.emit("turn_finished", text="", stop="blocked", warnings=[])
        return FAILED
    if reply is None:
        print(f"AMAZONIA: continuation stopped ({reason}). " + stop_text(reason, home.store, model, limits),
              file=err)
        # The first slice ended with slice_ended: the turn still gets its one turn_finished.
        stop = {"blocked": "blocked", "pending_proposal": "waiting_approval"}.get(reason, "budget")
        bus.emit("turn_finished", text="", stop=stop, warnings=[])
        return {"blocked": FAILED, "pending_proposal": WAITING}.get(reason, BUDGET)
    from .note_session import resumed_receipt
    outcome = TurnOutcome(reply, getattr(agent, "_memory_receipt", None),
                          resumed_receipt(home.store, getattr(agent, "session", None)))
    try:
        outcome.proposals = engine.new_proposals(started)
    except (Blocked, OSError, ValueError, TypeError):
        pass
    bus.emit("turn_finished", text=reply.get("text", ""), stop=outcome.stop, warnings=turn_warnings(reply))
    return outcome
