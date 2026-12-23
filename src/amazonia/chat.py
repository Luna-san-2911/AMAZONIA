"""Single Egin-powered conversational leader and trusted terminal."""
from __future__ import annotations
import json
import sys
from .actions import Actions
from .chat_terminal import ChatTerminal
from .core_tools import create_tools
from .storage import Blocked, ident
from .task_runtime import REPORTING_GUIDANCE
from .verification import describe_ssh_verification, verification_status, verify_ssh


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


def _check_ssh(home, session, alias, terminal, *, resume=False):
    def progress(stage, alias):
        if stage == "connection":
            terminal.line(f"Connecting to SSH profile {alias}...", style="dim")
        else:
            terminal.line("SSH authenticated. Checking pinned Remote readiness...", style="dim")

    receipt = verify_ssh(home, session, alias, resume=resume, progress=progress)
    for line in describe_ssh_verification(receipt):
        terminal.line(line)

def _acknowledge_behavior(home, session, receipt):
    """Optional learning index failure never discards a completed Egin response."""
    from .learning import acknowledge_session_guidance
    try:
        acknowledge_session_guidance(home.store, session, receipt)
    except (Blocked, OSError, ValueError):
        print("AMAZONIA: behavioral-context receipt pending reconciliation.")


def _display_proposals(terminal, pending):
    from .presentation import describe
    if not pending:
        return
    terminal.line()
    terminal.line("Pending approval", style="bold yellow")
    for rec in pending:
        terminal.line(describe(rec, brief=True))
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
    if reply.get("task", {}).get("phase") == "blocked":
        terminal.line("The last tool failed. Check /work before relying on this answer.", style="yellow")
    terminal.reply(reply["text"])
    _display_proposals(terminal, actions.pending(session))


def render(value):
    return json.dumps(value, indent=2, ensure_ascii=False, default=str)


def chat(home, *, model, session, plain=False):
    """Public interface: one process owns this conversation until exit."""
    if not model:
        print("Set AMAZONIA_MODEL to a configured provider:model, or use --model.", file=sys.stderr)
        return 2
    from .session_registry import open_interactive
    with open_interactive(home.store, session, model) as egin_session:
        return _chat_owned(home, model=model, session=session,
                           egin_session=egin_session, terminal=ChatTerminal(plain=plain))


def _command(user, home, session, egin_session, terminal, actions, agent):
    """Handle trusted local commands before considering model input."""
    if user == "/help":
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


def _steering_review(store, session, terminal):
    """Review each new Hub message once at a safe Home turn boundary."""
    from .hub import take_steering
    seen = store.get("hub_steering", session, {}).get("id")

    def review(last_id):
        nonlocal seen
        queued = store.get("hub_steering", session, {})
        if not queued.get("pending") or queued["id"] in {last_id, seen}:
            return None
        seen = queued["id"]
        terminal.line("New Hub message", style="bold green")
        terminal.line(queued["text"])
        if input("Include this message in the current turn? [y/N] ").strip().lower() != "y":
            terminal.line("Message kept in /hub-inbox.")
            return None
        return queued["id"], queued["text"], lambda: take_steering(store, session, queued["id"])

    return review


_NAVIGATOR_NEMOTRON_ROUTE = (
    "byok:chat-completions:https://api.navigator.ai.ufl.edu/v1|nemotron-3-super-120b-a12b"
)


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
    model_settings(model)
    verified_binary(home.store)
    actions = Actions(home)
    from .presentation import describe, exact_parameters, trusted_qc_review
    home.active_model = model
    agent = EginSession(home.store, egin_session, model, "",
                        create_tools(home, actions, session), local_session=True,
                        review_steering=_steering_review(home.store, session, terminal))
    terminal.line("AMAZONIA", style="bold green")
    terminal.line(f"Session {session}  |  {model}", style="dim")
    terminal.line("/help for commands  |  exit to close", style="dim")
    saved_check = verification_status(home, session)
    if saved_check and saved_check["status"] in {"blocked", "running"}:
        terminal.line(f"Unfinished SSH check for {saved_check['alias']}  |  /resume  /verification", style="yellow")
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
            pending = actions.pending(session)
            selection = None
            if user.lower() in {"yes", "approve", "proceed"} and len(pending) == 1:
                selection = pending[0]["id"]
            elif user.startswith("approve "):
                selection = user.split(maxsplit=1)[1]
            elif user.startswith("reject "):
                terminal.json(render(actions.reject(user.split(maxsplit=1)[1], session)))
                continue
            elif user.lower() == "pending":
                if pending:
                    _display_proposals(terminal, pending)
                else:
                    terminal.line("No pending approvals.", style="dim")
                continue
            elif user.startswith("details "):
                rec = actions.get(user.split(maxsplit=1)[1], session)
                terminal.json(exact_parameters(rec))
                continue
            if selection:
                rec = actions.get(selection, session)
                if rec["status"] != "pending":
                    raise Blocked("This proposal is no longer pending. Use /work " + selection + " to review it.")
                # Always present the exact record again. The model cannot
                # simulate this input or call execute() from a tool.
                terminal.line("Review requested action", style="bold yellow")
                terminal.line(describe(rec))
                if rec["action"] == "accept_campaign":
                    terminal.line(trusted_qc_review(home, rec))
                terminal.line("Exact approval fingerprint: " + rec["fingerprint"])
                if input(f"Authorize {rec['action']} ({selection})? [y/N] ").strip().lower() != "y":
                    print("Not executed.")
                    continue
                try:
                    with terminal.activity("Running approved action " + rec["action"].replace("_", " ")):
                        result = actions.execute(selection, session, rec["fingerprint"])
                except Exception:
                    receipt = actions.receipt(selection, session)
                    if receipt["status"] != "needs_reconciliation":
                        raise
                    terminal.line("Action needs reconciliation", style="bold yellow")
                    terminal.json(render(receipt))
                    follow_up = (f"Approved proposal {selection} needs reconciliation. Read its action_history result. "
                                 "Choose safe checks to learn what happened before proposing a recovery. "
                                 "Never replay a potentially applied effect.")
                else:
                    terminal.line("Action receipt", style="bold green")
                    if rec["action"] == "browser_check":
                        for item in result["viewports"]:
                            verdict = "passed" if item["passed"] else ", ".join(item["issues"]).replace("_", " ")
                            terminal.line(f"  {item['width']} x {item['height']}  |  {verdict}")
                            if item.get("screenshot"):
                                terminal.line("  " + item["screenshot"], style="dim")
                    else:
                        terminal.json(render(result))
                    outcome = actions.receipt(selection, session).get("verification", {})
                    if outcome:
                        terminal.line("Verification " + outcome["status"] + "  |  " + outcome["domain"])
                        if outcome.get("next_step"):
                            terminal.line(outcome["next_step"])
                    follow_up = (f"A trusted terminal executed proposal {selection}. "
                                 "Retrieve its recorded result with action_history. "
                                 "Continue within the approved scope; propose new effects for review. "
                                 "If the result provides a reusable verified lesson, inspect learning evidence.")
                # The immutable action receipt is saved before any continuation.
                # Result data cannot authorize a further action.
                from .project_memory import action_scope
                from .learning import session_guidance
                scope = action_scope(home.store, rec["action"], rec["parameters"])
                project = scope[0] if scope else ""
                learned, learning_receipt = session_guidance(
                    home.store, session, "core", project, rec["action"])
                agent.legacy_focus = home.store.get("session_focus", session, {}).get("project", "")
                agent.context_project = project or agent.legacy_focus
                agent.user_request = follow_up
                with terminal.activity("Preparing the action follow-up") as progress:
                    outcome = agent.turn(
                        follow_up + "\n\n" + _VERIFICATION_GUIDANCE
                        + ("\n\n<reviewed-behavior-reference>\n" + learned +
                           "\n</reviewed-behavior-reference>" if learned else ""),
                        progress=progress)
                _acknowledge_behavior(home, session, learning_receipt)
                _display_turn(home, session, outcome, None, actions, terminal)
                continue
            if user == "/hub-inbox":
                from .hub import take_steering
                queued = home.store.get("hub_steering", session, {})
                if not queued.get("pending"):
                    terminal.line("No Hub message is waiting.", style="dim")
                    continue
                checkpoint = home.store.get("egin_sessions", egin_session, {})
                if checkpoint.get("last_steering_id") == queued["id"]:
                    take_steering(home.store, session, queued["id"])
                    terminal.line("This message already reached the saved turn. Use /work for its status.")
                    continue
                terminal.line("Queued Hub message", style="bold green")
                terminal.line(queued["text"])
                if input("Send this message to the agent? [y/N] ").strip().lower() != "y":
                    continue
                # Dequeued content enters the model path directly, never the
                # terminal command, SSH, or approval parser above.
                user, steering_id = queued["text"], queued["id"]
            with terminal.activity("Preparing conversation context") as progress:
                prompt, memory_receipt, learning_receipt = _prepare_prompt(home, agent, session, user)
                if steering_id is None:
                    reply = agent.turn(prompt, progress=progress)
                else:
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
