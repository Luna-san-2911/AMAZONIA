"""Trusted terminal review of model proposals: decisions, execution and the follow-up turn.

Only operator input reaches this path. The model cannot simulate it or call execute()
from a tool, and result data never authorizes a further action.
"""
from __future__ import annotations

from .chat_engine import ChatEngine
from .chat_display import _acknowledge_behavior, _display_proposals, _display_turn, render
from .storage import Blocked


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
    """Run the approved action once through the shared engine; return the follow-up request."""
    done = ChatEngine(None, None, actions, session).execute_approved(rec, selection, activity=terminal.activity)
    if done.status == "expired":
        # It expired while the y/N was open: execute refused before any change.
        terminal.line(f"Proposal {selection} expired before it started; nothing ran. "
                      "Reject it and ask again.", style="bold yellow")
        return None
    if done.status == "failed":
        terminal.line("Action failed before any effect; nothing was executed", style="bold yellow")
        terminal.json(render(done.receipt))
        return done.follow_up
    if done.status == "needs_reconciliation":
        terminal.line("Action needs reconciliation", style="bold yellow")
        terminal.json(render(done.receipt))
        return done.follow_up
    result = done.result
    terminal.line("Action receipt", style="bold green")
    if rec["action"] == "browser_check":
        for item in result["viewports"]:
            verdict = "passed" if item["passed"] else ", ".join(item["issues"]).replace("_", " ")
            terminal.line(f"  {item['width']} x {item['height']}  |  {verdict}")
            if item.get("screenshot"):
                terminal.line("  " + item["screenshot"], style="dim")
    else:
        terminal.json(render(result))
    outcome = done.receipt.get("verification", {})
    if outcome:
        terminal.line("Verification " + outcome["status"] + "  |  " + outcome["domain"])
        if outcome.get("next_step"):
            terminal.line(outcome["next_step"])
    return done.follow_up


def _follow_up_turn(rec, follow_up, home, session, agent, actions, terminal):
    with terminal.activity("Preparing the action follow-up") as progress:
        outcome, learning_receipt = ChatEngine(home, agent, actions, session).follow_up_turn(rec, follow_up, progress)
    _acknowledge_behavior(home, session, learning_receipt)
    _display_turn(home, session, outcome, None, actions, terminal)
