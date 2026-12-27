"""Trusted terminal review of model proposals: decisions, execution and the follow-up turn.

Only operator input reaches this path. The model cannot simulate it or call execute()
from a tool, and result data never authorizes a further action.
"""
from __future__ import annotations

from .chat_display import _acknowledge_behavior, _display_proposals, _display_turn, render
from .storage import Blocked
from .tool_errors import ToolError


_BARE_YES = {"y", "yes", "approve", "proceed"}


def _review_input(user, home, session, agent, actions, terminal):
    """Handle a review decision; return False when the input is not one."""
    from .presentation import exact_parameters
    pending = actions.pending(session)
    selection = None
    own = [rec for rec in pending if not rec.get("archived_chat")]
    # F3.4: a bare "y" too (dogfood r39-coder sent it to the model three times). The exact
    # record is still shown and needs the [y/N] below.
    if user.lower() in _BARE_YES and len(pending) == 1 and own:
        selection = pending[0]["id"]
    elif user.lower() in _BARE_YES and pending and not own:
        # A proposal from an archived chat under this name is never taken by a bare yes.
        terminal.line(f"The pending proposal is from archived chat {pending[0]['archived_chat']}; "
                      "review it with details <id> and approve it with approve <id>.", style="yellow")
        return True
    elif user.startswith("approve "):
        selection = user.split(maxsplit=1)[1]
    elif user.startswith("reject "):
        terminal.json(render(actions.reject(user.split(maxsplit=1)[1], session)))
        return True
    elif user.lower() == "pending":
        if pending:
            _display_proposals(terminal, pending)
        else:
            terminal.line("No pending approvals.", style="dim")
        return True
    elif user.startswith("details "):
        rec = actions.get(user.split(maxsplit=1)[1], session)
        terminal.json(exact_parameters(rec))
        return True
    if not selection:
        return False
    _approve(selection, home, session, agent, actions, terminal)
    return True


def _approve(selection, home, session, agent, actions, terminal):
    from .presentation import describe, trusted_qc_review
    from .session_registry import predecessor_proposals
    rec = actions.get(selection, session)
    if rec["status"] != "pending":
        raise Blocked("This proposal is no longer pending. Use /work " + selection + " to review it.")
    from .proposal_expiry import require_fresh
    require_fresh(home.store, rec)  # before the y/N: an expired proposal is reject-only
    archived_chat = predecessor_proposals(home.store, session).get(rec["id"])
    # Always present the exact record again. The model cannot
    # simulate this input or call execute() from a tool.
    terminal.line("Review requested action", style="bold yellow")
    terminal.line(describe(rec))
    if rec["action"] == "accept_campaign":
        terminal.line(trusted_qc_review(home, rec))
    terminal.line("Exact approval fingerprint: " + rec["fingerprint"])
    if archived_chat:
        terminal.line(f"From archived chat {archived_chat}, not proposed in this chat.", style="yellow")
    if input(f"Authorize {rec['action']} ({selection})? [y/N] ").strip().lower() != "y":
        print("Not executed.")
        return
    follow_up = _execute(rec, selection, session, actions, terminal)
    if follow_up is None:  # expired before it started: no receipt, no model turn
        return
    if archived_chat:
        # This chat's model did not propose it: the receipt is shown, no model turn follows.
        terminal.line(f"No model follow-up: the proposal is from archived chat {archived_chat}. "
                      f"/work {selection} shows its receipt.", style="dim")
        return
    _follow_up_turn(rec, follow_up, home, session, agent, actions, terminal)


def _execute(rec, selection, session, actions, terminal):
    """Run the approved action once; return the follow-up request for the model."""
    try:
        with terminal.activity("Running approved action " + rec["action"].replace("_", " ")):
            result = actions.execute(selection, session, rec["fingerprint"])
    except ToolError as exc:
        if not exc.details.get("state", "").startswith("expired"):
            raise
        # It expired while the y/N was open: execute refused before any change.
        terminal.line(f"Proposal {selection} expired before it started; nothing ran. "
                      "Reject it and ask again.", style="bold yellow")
        return None
    except Exception:
        receipt = actions.receipt(selection, session)
        if receipt["status"] == "failed":
            terminal.line("Action failed before any effect; nothing was executed", style="bold yellow")
            terminal.json(render(receipt))
            return (f"Approved proposal {selection} failed before any effect, so nothing was executed. "
                    "Read its action_history result. Correct the reported precondition and "
                    "propose a new action only if it is still needed.")
        if receipt["status"] != "needs_reconciliation":
            raise
        terminal.line("Action needs reconciliation", style="bold yellow")
        terminal.json(render(receipt))
        return (f"Approved proposal {selection} needs reconciliation. Read its action_history result. "
                "Choose safe checks to learn what happened before proposing a recovery. "
                "Never replay a potentially applied effect.")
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
    return (f"A trusted terminal executed proposal {selection}. "
            "Retrieve its recorded result with action_history. "
            "Continue within the approved scope; propose new effects for review. "
            "If the result provides a reusable verified lesson, inspect learning evidence.")


def _follow_up_turn(rec, follow_up, home, session, agent, actions, terminal):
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
    # The approved action ran before this turn: its receipt is the turn's first execution
    # outcome, so a reply after a failed action is flagged like one after a failed run.
    from .task_runtime import execution_failed
    failed = execution_failed(actions.receipt(rec["id"], session))
    agent.prior_execution = None if failed is None else {"tool": rec["action"], "failed": failed}
    try:
        with terminal.activity("Preparing the action follow-up") as progress:
            outcome = agent.turn(
                follow_up
                + ("\n\n<reviewed-behavior-reference>\n" + learned +
                   "\n</reviewed-behavior-reference>" if learned else ""),
                progress=progress)
    finally:
        agent.prior_execution = None
    _acknowledge_behavior(home, session, learning_receipt)
    _display_turn(home, session, outcome, None, actions, terminal)
