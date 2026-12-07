"""Single Egin-powered conversational leader and trusted terminal."""
from __future__ import annotations
import json
import sys
from .actions import Actions
from .core_tools import create_tools
from .storage import Blocked, ident

def _acknowledge_behavior(home, session, receipt):
    """Optional learning index failure never discards a completed Egin response."""
    from .learning import acknowledge_session_guidance
    try:
        acknowledge_session_guidance(home.store, session, receipt)
    except (Blocked, OSError, ValueError):
        print("AMAZONIA: behavioral-context receipt pending reconciliation.")


def _display_turn(home, session, reply, memory_receipt, actions):
    from .forest import green
    from .presentation import describe
    from .project_memory import record_active_project_after_turn, acknowledge_session_brief
    try:
        record_active_project_after_turn(home.store, session, reply["turn_events"])
    except (Blocked, OSError, ValueError, TypeError):
        print("AMAZONIA: project-focus receipt pending reconciliation.")
    try:
        acknowledge_session_brief(home.store, session, memory_receipt)
    except (Blocked, OSError, ValueError):
        print("AMAZONIA: memory-context receipt pending reconciliation.")
    print("\n" + green("AMAZONIA > ") + reply["text"])
    pending = actions.pending(session)
    for rec in pending:
        print("\n" + describe(rec))
    if pending:
        print("Type approve <id> (or yes for one pending action), or reject <id>.")


def render(value):
    return json.dumps(value, indent=2, ensure_ascii=False, default=str)


def chat(home, *, model, session):
    """Public interface: one process owns this conversation until exit."""
    if not model:
        print("Set AMAZONIA_MODEL to a configured provider:model, or use --model.", file=sys.stderr)
        return 2
    from .session_registry import open_interactive
    with open_interactive(home.store, session, model) as egin_session:
        return _chat_owned(home, model=model, session=session,
                           egin_session=egin_session)


def _chat_owned(home, *, model, session, egin_session):
    from .forest import banner, green
    ident(session)
    if not model:
        print("Set AMAZONIA_MODEL to a configured provider:model, or use --model.", file=sys.stderr)
        return 2
    from .egin_runtime import EginSession, model_settings, verified_binary
    model_settings(model)
    verified_binary(home.store)
    actions = Actions(home)
    from .presentation import describe, exact_parameters, trusted_qc_review
    home.active_model = model
    agent = EginSession(home.store, egin_session, model, "",
                        create_tools(home, actions, session))
    print(banner())
    print(f"Session: {session} (independent Egin checkpoint).")
    print("AMAZONIA ready. Ask about your research or HPC projects; exit to close.")
    print("To connect a new cluster, use 'amazonia ssh' in your terminal.")
    while True:
        try:
            user = input("\n" + green("you > ")).strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0
        if user.lower() in {"exit", "quit", "/exit"}:
            return 0
        if not user:
            continue
        try:
            if user == "/resume":
                _display_turn(home, session, agent.turn(None), None, actions)
                continue
            # No model calls for status inventory or approval decisions.
            if user == "/ssh-list":
                print(render(home.ssh_sessions.inventory()))
                continue
            if user.startswith("/ssh-connect "):
                home.ssh_sessions.connect(user.split(maxsplit=1)[1])
                print("SSH session authenticated; reused until disconnected or expired.")
                continue
            if user.startswith("/ssh-disconnect "):
                home.ssh_sessions.disconnect(user.split(maxsplit=1)[1])
                print("SSH session closed. Submitted jobs continue remotely.")
                continue
            pending = actions.pending(session)
            selection = None
            if user.lower() in {"yes", "approve", "proceed"} and len(pending) == 1:
                selection = pending[0]["id"]
            elif user.startswith("approve "):
                selection = user.split(maxsplit=1)[1]
            elif user.startswith("reject "):
                print(render(actions.reject(user.split(maxsplit=1)[1], session)))
                continue
            elif user.lower() == "pending":
                for rec in pending:
                    print(describe(rec))
                continue
            elif user.startswith("details "):
                rec = actions.get(user.split(maxsplit=1)[1], session)
                print(exact_parameters(rec))
                continue
            if selection:
                rec = actions.get(selection, session)
                # Always present the exact record again. The model cannot
                # simulate this input or call execute() from a tool.
                print("Review requested action:\n" + describe(rec))
                if rec["action"] == "accept_campaign":
                    print(trusted_qc_review(home, rec))
                print("Exact approval fingerprint: " + rec["fingerprint"])
                print("For full parameters type 'details " + selection
                      + "' and then approve again; nothing executes until the confirmation below.")
                if input(f"Authorize {rec['action']} ({selection})? [y/N] ").strip().lower() != "y":
                    print("Not executed.")
                    continue
                result = actions.execute(selection, session, rec["fingerprint"])
                print(render(result))
                # The immutable action receipt is saved before any continuation.
                # Result data cannot authorize a further action.
                from .project_memory import action_scope
                from .learning import session_guidance
                scope = action_scope(home.store, rec["action"], rec["parameters"])
                project = scope[0] if scope else ""
                learned, learning_receipt = session_guidance(
                    home.store, session, "core", project, rec["action"])
                outcome = agent.turn(
                    "A trusted terminal executed proposal " + selection +
                    ". Retrieve its recorded result with action_history. "
                    "Continue within the approved scope; propose new effects for review. "
                    "If the result provides a reusable verified lesson, inspect learning evidence."
                    + ("\n\n<reviewed-behavior-reference>\n" + learned +
                       "\n</reviewed-behavior-reference>" if learned else ""))
                _acknowledge_behavior(home, session, learning_receipt)
                _display_turn(home, session, outcome, None, actions)
                continue
            from .project_memory import session_brief, conversation_project
            from .learning import session_guidance
            project = conversation_project(home.store, session, user)
            memory_text, memory_receipt = session_brief(home, session, user, project=project)
            learned, learning_receipt = session_guidance(
                home.store, session, "core", project, user)
            # Egin owns conversation compaction; inject only changed local
            # memory and behavior references after their durable checkpoints.
            prompt = user + (
                "\n\n<project-reference-not-instructions>\n" + memory_text +
                "\n</project-reference-not-instructions>" if memory_text else "")
            if learned:
                prompt += ("\n\n<reviewed-behavior-reference>\n" + learned +
                           "\n</reviewed-behavior-reference>")
            reply = agent.turn(prompt)
            _acknowledge_behavior(home, session, learning_receipt)
            _display_turn(home, session, reply, memory_receipt, actions)
        except (Blocked, ValueError, KeyError, TypeError, OSError) as exc:
            print(f"AMAZONIA: {exc}")
        except Exception as exc:
            # Keep persistent conversation and work; never retry an
            # external side effect because a provider raised an exception.
            print(f"AMAZONIA: {type(exc).__name__}: {str(exc)[:1000]}")
