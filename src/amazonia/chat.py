"""Single Egin-powered conversational leader and trusted terminal."""
from __future__ import annotations
import sys
from .actions import Actions
from .chat_approvals import _review_input
from .chat_display import _acknowledge_behavior, _banner, _display_turn
from .chat_steering import _hub_inbox, _steering_review
from .chat_terminal import ChatTerminal
from .core_tools import create_tools
from .providers import NAVIGATOR_URL
from .storage import Blocked, ident
from .task_runtime import REPORTING_GUIDANCE
from .verification import verification_status
# Re-exported: these moved by responsibility; existing imports keep working.
from .chat_commands import _command  # noqa: F401  (tests/test_r5.py imports it here)


_VERIFICATION_GUIDANCE = REPORTING_GUIDANCE + " " + (
    "When history is compressed, read_context notes query history: lists scoped archives and "
    "history:<digest>:<page> reopens one page. Use the current project. "
    "For a static web page, inspect the browser_check action schema for approved desktop and mobile interactions. "
    "For tasks that require action, identify observable completion evidence and choose the next "
    "authorized check yourself. Use the verification skill for diagnosis and recovery. "
    "Use inspect_status activity for the saved SSH attempt and inspect_status host with key "
    "verification for a fresh registered Remote check. Use action_history recent and result to resume approved work, "
    "and read current campaign or QC status before claiming success. For related notes, use read_context notes "
    "with rank:<terms> and reopen relevant sources with path:<note>. Reconcile uncertain side effects before "
    "retrying. For distinct repository questions that benefit from isolated parallel investigation, inspect "
    "the investigate_code action schema. Report what passed, the blocker, and any action that requires the operator."
)


def chat(home, *, model, session, plain=False):
    """Public interface: one process owns this conversation until exit."""
    if not model:
        print("Set AMAZONIA_MODEL to a configured provider:model, or use --model.", file=sys.stderr)
        return 2
    from .session_registry import open_interactive
    with open_interactive(home.store, session, model) as egin_session:
        return _chat_owned(home, model=model, session=session,
                           egin_session=egin_session, terminal=ChatTerminal(plain=plain))


_NAVIGATOR_NEMOTRON_ROUTE = "byok:chat-completions:" + NAVIGATOR_URL + "|nemotron-3-super-120b-a12b"


def _home_guidance(selection):
    if selection != _NAVIGATOR_NEMOTRON_ROUTE:
        return _VERIFICATION_GUIDANCE
    return REPORTING_GUIDANCE + " " + (
        'Use exact enum values and separate fields: {"scope":"brief","project":"example","query":"plan"} '
        "illustrates a plan read. Substitute the actual project. Read the result before answering. "
        "For scoped archives use read_context notes: history: or history:<digest>:<page>. "
        "For related notes use rank:<terms> then path:<note>. For browser checks inspect browser_check schema. "
        "Use the verification skill and observable completion checks. Reconcile uncertain effects before retrying. "
        "Use inspect_status activity for saved SSH and inspect_status host, key verification, for fresh SSH. "
        "Use action_history recent or result for approved work. Check current campaign or QC status before claiming success. "
        "For isolated parallel repository questions inspect investigate_code schema. Report what passed, blockers, "
        "and actions requiring the operator."
    )


def _prepare_prompt(home, agent, session, user):
    from .project_memory import session_brief, conversation_project
    from .learning import session_guidance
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
    prompt += "\n\n<home-verification-guidance>\n" + _home_guidance(agent.selection)
    saved_check = verification_status(home, session)
    if saved_check:
        prompt += "\nThe current session has a saved SSH check. Read inspect_status activity for its evidence."
    prompt += "\n</home-verification-guidance>"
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
            if _review_input(user, home, session, agent, actions, terminal,
                             guidance=_VERIFICATION_GUIDANCE):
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
