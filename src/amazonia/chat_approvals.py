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
    # This includes a bare "y"; the exact record is still shown and needs the [y/N] confirmation.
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


def review_and_confirm(selection, home, session, actions, terminal):
    """Show the exact record and fingerprint and ask [y/N]; return (rec, archived_chat) or None.

    Shared by the chat and `amazonia approve`: one display, one question. None means the
    owner declined (nothing runs). Raises Blocked for a non-pending or expired proposal."""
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
        return None
    return rec, archived_chat


def _approve(selection, home, session, agent, actions, terminal):
    reviewed = review_and_confirm(selection, home, session, actions, terminal)
    if reviewed is None:
        return
    rec, archived_chat = reviewed
    follow_up = _execute(rec, selection, session, actions, terminal)
    if follow_up is None:  # expired before it started: no receipt, no model turn
        return
    if archived_chat:
        # This chat's model did not propose it: the receipt is shown, no model turn follows.
        terminal.line(f"No model follow-up: the proposal is from archived chat {archived_chat}. "
                      f"/work {selection} shows its receipt.", style="dim")
        return
    _follow_up_turn(rec, follow_up, home, session, agent, actions, terminal)


def _execute(rec, selection, session, actions, terminal, via="terminal"):
    """Run the approved action once through the shared engine; return the follow-up request.

    `via` is the approving surface recorded in the receipt (`terminal-cli` for amazonia approve)."""
    done = ChatEngine(None, None, actions, session).execute_approved(
        rec, selection, activity=terminal.activity, via=via)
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
        if rec["action"] == "remember" and isinstance(result, dict) and isinstance(result.get("line"), str):
            terminal.line(result["line"], style="dim")
        else:
            terminal.json(render(result))
    outcome = done.receipt.get("verification", {})
    if outcome:
        terminal.line("Verification " + outcome["status"] + "  |  " + outcome["domain"])
        if outcome.get("next_step"):
            terminal.line(outcome["next_step"])
    return done.follow_up


def _follow_up_turn(rec, follow_up, home, session, agent, actions, terminal):
    if not actions.claim_follow_up(rec["id"], session, "terminal"):
        return  # another process already runs this proposal's follow-up
    with terminal.activity("Preparing the action follow-up") as progress:
        outcome, notes_receipt = ChatEngine(home, agent, actions, session).follow_up_turn(rec, follow_up, progress)
    _acknowledge_behavior(home, session, notes_receipt)
    _display_turn(home, session, outcome, None, actions, terminal)


def _pick_up(engine, home, session, actions, terminal):
    """Run the follow-up of approvals made with `amazonia approve` since the last look, once each."""
    from .events import EventBus, TerminalSink
    if not engine.pickable():
        return
    with terminal.activity("Picking up an approval from the terminal") as progress:
        outcomes = engine.pick_up(EventBus(session, TerminalSink(progress)), surface="terminal")
    for outcome in outcomes:
        terminal.line(f"Picked up approval {outcome.id} from the terminal", style="dim")
        try:
            receipt = actions.receipt(outcome.id, session)
            result = receipt.get("result", {}) if isinstance(receipt, dict) else {}
            if (isinstance(receipt, dict) and receipt.get("action") == "remember"
                    and isinstance(result, dict) and isinstance(result.get("line"), str)):
                terminal.line(result["line"], style="dim")
        except (Blocked, KeyError, TypeError, ValueError):
            pass
        if outcome.error:
            terminal.line("AMAZONIA: " + outcome.error, style="yellow")
        elif outcome.reply is not None:
            _display_turn(home, session, outcome.reply, None, actions, terminal)
