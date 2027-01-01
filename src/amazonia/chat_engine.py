"""UI-agnostic core of one Home chat turn, shared by the terminal, `amazonia run` and later ACP.

It prepares the prompt, runs the Egin turn, collects the proposals the turn created and
reports all of it as events. It never approves or executes a proposal and it prints nothing:
the terminal loop (chat.py) and the headless run decide what to do with the result.
"""
from __future__ import annotations

import time
from contextlib import nullcontext
from dataclasses import dataclass, field

from .action_effects import NEVER_AUTO, effect_class, is_floor
from .candidate_guard import begin_live_context, clear_live_context
from .context_window import compaction_count
from .egin_runtime import TurnBudgetExhausted
from .events import EventBus, Observer, turn_warnings
from .storage import Blocked
from .tool_errors import ToolError
from .verification import verification_status


def prepare_prompt(home, agent, session, user, *, verification=verification_status):
    """Record the user turn and build the model prompt with its reviewed reference blocks.

    `verification` is the saved-SSH-check lookup; chat._prepare_prompt passes its own module's
    name for it, which existing tests replace."""
    from .project_memory import session_brief, conversation_project
    from .note_session import session_index
    from .user_turn import record_user_turn
    record_user_turn(home.store, session, user)
    project = conversation_project(home.store, session, user)
    memory_text, memory_receipt = session_brief(home, session, user, project=project)
    legacy_focus = home.store.get("session_focus", session, {}).get("project", "")
    learned, notes_receipt = session_index(home, session, project,
                                           checkpoint=getattr(agent, "session", session),
                                           legacy_focus=legacy_focus)
    agent.legacy_focus = legacy_focus
    agent.context_project = project
    agent.user_request = user
    if project:
        paths = home.vault.related_sources(project, user)
        if paths:
            memory_text += "\nRelated project sources (reopen with path: as needed) " + paths
    if memory_text or learned:
        # These blocks contain retained researcher notes or project observations. Mark the
        # current turn before either block is delivered to the model.
        from .user_turn import mark_outside_result
        mark_outside_result(home.store, session, "prompt_material")
    prompt = user + (
        "\n\n<project-reference-not-instructions>\n" + memory_text +
        "\n</project-reference-not-instructions>" if memory_text else "")
    if learned:
        prompt += "\n\n" + learned
    # Static Home guidance is in the system prompt (model_profiles). Only session state that
    # can change between turns rides on the message.
    if verification(home, session):
        prompt += ("\n\n<home-session-state>\nThe current session has a saved SSH check. "
                   "Read inspect_status activity for its evidence.\n</home-session-state>")
    return prompt, memory_receipt, notes_receipt


def awaiting(home, session, rec):
    """Who can approve this proposal: `terminal` (floor or NEVER_AUTO), `auto` (a grant covers
    it), else `client` (any surface that shows the exact record and fingerprint)."""
    action = rec.get("action")
    if is_floor(action) or action in NEVER_AUTO:
        return "terminal"
    from .class_grants import find
    try:
        if find(home.store, action, session, rec.get("parameters"), home):
            return "auto"
    except Exception:  # noqa: BLE001 - an unreadable grant means ask
        pass
    return "client"


def needs_terminal(rec):
    """True for a floor-class or NEVER_AUTO proposal: only the trusted terminal y/N may approve it."""
    action = rec.get("action")
    return is_floor(action) or action in NEVER_AUTO


SURFACE_WORDING = {"terminal": "in the terminal", "terminal-cli": "in the terminal (amazonia approve)",
                   "client": "in the client (ACP)"}


def follow_up_text(selection, status, via):
    """The request the model gets after an approved proposal ran (status executed, failed or
    needs_reconciliation). One text for every surface and for a pick-up, naming the approver truthfully."""
    if status == "failed":
        return (f"Approved proposal {selection} failed before any effect, so nothing was executed. "
                "Read its action_history result. Correct the reported precondition and "
                "propose a new action only if it is still needed.")
    if status == "needs_reconciliation":
        return (f"Approved proposal {selection} needs reconciliation. Read its action_history result. "
                "Choose safe checks to learn what happened before proposing a recovery. "
                "Never replay a potentially applied effect.")
    return (f"The owner approved proposal {selection} {SURFACE_WORDING.get(via, SURFACE_WORDING['terminal'])} "
            "and it was executed. "
            "Retrieve its recorded result with action_history. "
            "Continue within the approved scope; propose new effects for review. "
            "If the user asks to keep a reusable lesson, propose remember for terminal approval.")


@dataclass
class Executed:
    """What running one approved proposal did, for any surface to show.

    `status` is executed, expired (nothing ran), failed (before any effect) or needs_reconciliation.
    `follow_up` is the request the model gets next (None when nothing ran)."""
    status: str
    follow_up: str | None = None
    result: object = None
    receipt: dict | None = None


@dataclass
class ApprovalOutcome:
    status: str
    reply: dict | None = None
    proposals: list = field(default_factory=list)
    receipt: dict | None = None
    id: str = ""
    error: str = ""  # a follow-up turn that failed or spent its budget (the claim stays: never run twice)


@dataclass
class TurnOutcome:
    """What a finished turn produced, for any surface to render."""
    reply: dict
    memory_receipt: object = None
    notes_receipt: object = None
    proposals: list = field(default_factory=list)  # records created during this turn

    @property
    def stop(self):
        return "waiting_approval" if self.proposals else "end_turn"


class ChatEngine:
    def __init__(self, home, agent, actions, session, *, prepare=None):
        self.home, self.agent, self.actions, self.session = home, agent, actions, session
        self.prepare = prepare or prepare_prompt

    def new_proposals(self, since):
        return [rec for rec in self.actions.pending(self.session) if (rec.get("created_at") or 0) >= since]

    def run_turn(self, user, bus=None, *, steering_id=None, budget_continues=None):
        """One user turn. Raises what the turn raises (after an `error` event), so each surface
        keeps its own handling: the terminal prints it, `run` maps it to an exit code.

        `budget_continues()` says the surface will continue a spent budget by itself: the slice then
        ends with `slice_ended(budget)` and the turn's single `turn_finished` comes at the end."""
        bus = bus or EventBus(self.session)
        started = time.time()
        bus.emit("turn_started", text=user)
        memory_receipt = notes_receipt = None
        candidate_context = None
        keep_candidate_context = False
        clear_live_context(self.agent)
        try:
            prompt, memory_receipt, notes_receipt = self.prepare(self.home, self.agent, self.session, user)
            if steering_id is None and isinstance(user, str) and getattr(self.agent, "home_chat", False):
                from .user_turn import _row
                turn = _row(self.home.store, self.session).get("turn")
                if type(turn) is int and turn > 0:
                    candidate_context = begin_live_context(
                        self.home, self.agent, self.session, turn, user,
                        getattr(self.agent, "context_project", ""),
                    )
            if candidate_context is not None and getattr(self.agent, "local_session", False):
                from .egin_runtime import protected_candidate_route_enabled
                from .user_turn import outside_result_in_turn, tainted

                store = self.home.store
                if (protected_candidate_route_enabled(store, self.agent.selection)
                        and not outside_result_in_turn(store, self.session)
                        and not tainted(store, self.session)):
                    prompt += (
                        "\n\nFor a clearly stated lasting preference or correction in the original "
                        "researcher message, you may propose memory_candidate with project "
                        "(blank for shared), name, type, description, text, and support containing "
                        "start and end. Use zero-based Unicode character offsets into the original "
                        "message, end exclusive, spanning the complete statement. Paraphrase the "
                        "lesson without quoting it or including credentials. Manual remember "
                        "still requires terminal approval."
                    )
            self._seed_compactions(bus)
            observer = Observer(bus)
            if steering_id is None:
                reply = self.agent.turn(prompt, progress=observer)
            else:
                from .hub import take_steering
                reply = self.agent.turn(prompt, progress=observer, steering_id=steering_id)
                take_steering(self.home.store, self.session, steering_id)
        except Exception as exc:
            if isinstance(exc, TurnBudgetExhausted):
                self._remember_pending(memory_receipt, notes_receipt)
                if budget_continues is not None:
                    try:
                        keep_candidate_context = bool(budget_continues())
                    except Exception:  # noqa: BLE001 - ownership errors clear the live authority
                        keep_candidate_context = False
            self._failed(bus, exc, continues=keep_candidate_context)
            raise
        finally:
            if not keep_candidate_context:
                clear_live_context(self.agent, candidate_context)
        outcome = TurnOutcome(reply, memory_receipt, notes_receipt)
        try:
            outcome.proposals = self.new_proposals(started)
        except (Blocked, OSError, ValueError, TypeError):
            pass  # the terminal lists pending proposals itself; events are display only
        self._proposal_events(bus, outcome.proposals)
        bus.emit("turn_finished", text=reply.get("text", ""), stop=outcome.stop,
                 warnings=turn_warnings(reply))
        return outcome

    def _remember_pending(self, memory_receipt, notes_receipt):
        from .note_session import remember_pending
        self.agent._memory_receipt = memory_receipt
        remember_pending(self.home.store, getattr(self.agent, "session", None), notes_receipt)

    def _seed_compactions(self, bus):
        session = getattr(self.agent, "session", self.session)
        project = getattr(self.agent, "context_project", "")
        legacy_focus = getattr(self.agent, "legacy_focus", "")
        bus.grammar.announced = compaction_count(self.home.store, session, project, legacy_focus)

    @staticmethod
    def _failed(bus, exc, continues=None):
        if isinstance(exc, TurnBudgetExhausted) and continues:
            bus.emit("slice_ended", reason="budget")
            return
        from .provider_errors import ProviderRefused
        status = getattr(exc, "http_status", None)  # a ProviderRefused says which status the endpoint sent
        message = str(exc)[:1000] if isinstance(exc, ProviderRefused) else f"{type(exc).__name__}: {str(exc)[:500]}"
        bus.emit("error", message=message,
                 **({"http_status": status} if type(status) is int else {}))
        bus.emit("turn_finished", text="",
                 stop="budget" if isinstance(exc, TurnBudgetExhausted) else "blocked", warnings=[])

    def _proposal_events(self, bus, proposals):
        for rec in proposals:
            bus.emit("proposal", id=rec["id"], action=rec.get("action"),
                     effect_class=effect_class(rec.get("action")) or "unknown",
                     fingerprint=rec.get("fingerprint", ""),
                     awaiting=awaiting(self.home, self.session, rec))

    # -- approvals: one code path for the terminal y/N and for a client such as ACP ----------

    def execute_approved(self, rec, selection, *, activity=None, via="terminal"):
        """Run the approved action once and say what happened. It prints nothing.

        The caller has already shown the exact record and obtained the decision. Only an
        unexpected failure with no failed/needs_reconciliation receipt is raised.
        `via` is the approving surface recorded in the receipt (actions.APPROVED_VIA)."""
        activity = activity or (lambda text: nullcontext())
        actions, session = self.actions, self.session
        try:
            with activity("Running approved action " + rec["action"].replace("_", " ")):
                result = actions.execute(selection, session, rec["fingerprint"], approved_via=via)
        except ToolError as exc:
            if not exc.details.get("state", "").startswith("expired"):
                raise
            return Executed("expired")  # it expired before it started: no receipt, no model turn
        except Exception:
            receipt = actions.receipt(selection, session)
            if receipt["status"] == "failed":
                return Executed("failed", receipt=receipt,
                                follow_up=follow_up_text(selection, "failed", via))
            if receipt["status"] != "needs_reconciliation":
                raise
            return Executed("needs_reconciliation", receipt=receipt,
                            follow_up=follow_up_text(selection, "needs_reconciliation", via))
        return Executed("executed", result=result, receipt=actions.receipt(selection, session),
                        follow_up=follow_up_text(selection, "executed", via))

    def follow_up_turn(self, rec, follow_up, progress):
        """The model turn after an approved action; returns (reply, learning receipt).

        The immutable action receipt is saved before it and result data cannot authorize a
        further action."""
        from .project_memory import action_scope
        from .note_session import session_index
        home, session, agent = self.home, self.session, self.agent
        scope = action_scope(home.store, rec["action"], rec["parameters"])
        legacy_focus = home.store.get("session_focus", session, {}).get("project", "")
        project = scope[0] if scope else legacy_focus
        learned, notes_receipt = session_index(home, session, project,
                                               checkpoint=getattr(agent, "session", session),
                                               legacy_focus=legacy_focus)
        if learned:
            from .user_turn import mark_outside_result
            mark_outside_result(home.store, session, "prompt_material")
        agent.legacy_focus = legacy_focus
        agent.context_project = project
        agent.user_request = follow_up
        if isinstance(progress, Observer):
            self._seed_compactions(progress.bus)
        # The approved action ran before this turn: its receipt is the turn's first execution
        # outcome, so a reply after a failed action is flagged like one after a failed run.
        from .task_runtime import execution_failed
        failed = execution_failed(self.actions.receipt(rec["id"], session))
        agent.prior_execution = None if failed is None else {"tool": rec["action"], "failed": failed}
        try:
            reply = agent.turn(
                follow_up + ("\n\n" + learned if learned else ""),
                progress=progress)
        except TurnBudgetExhausted:
            self._remember_pending(None, notes_receipt)
            raise
        finally:
            agent.prior_execution = None
        return reply, notes_receipt

    def approve(self, rec_id, fingerprint, bus=None):
        """Approve and run one proposal for a surface that is not the trusted terminal.

        Refuses on its own, whatever the caller checked: a floor-class or NEVER_AUTO action
        (terminal only), a fingerprint other than the stored one, a proposal that is not
        pending or has expired, and a proposal from an archived chat."""
        from .proposal_expiry import require_fresh
        from .session_registry import predecessor_proposals
        bus = bus or EventBus(self.session)
        rec = self.actions.get(rec_id, self.session)
        if needs_terminal(rec):
            raise Blocked(f"{rec.get('action')} needs approval in the trusted terminal; "
                          "no other surface can approve it")
        if rec["status"] != "pending":
            raise Blocked("This proposal is no longer pending.")
        if rec["fingerprint"] != fingerprint:
            raise Blocked("The approval fingerprint does not match this proposal")
        require_fresh(self.home.store, rec)
        if predecessor_proposals(self.home.store, self.session).get(rec["id"]):
            raise Blocked("This proposal is from an archived chat; approve it in the trusted terminal")
        started = time.time()
        done = self.execute_approved(rec, rec_id, via="client")
        bus.emit("approval_result", id=rec_id, status=done.status)
        outcome = ApprovalOutcome(done.status, receipt=done.receipt, id=rec_id)
        if done.follow_up is None or not self.actions.claim_follow_up(rec_id, self.session, "client"):
            return outcome
        try:
            self._follow(rec, done.follow_up, bus, started, outcome)
        except Exception as exc:
            self._failed(bus, exc)
            raise
        return outcome

    def _follow(self, rec, follow_up, bus, started, outcome):
        """The model turn after an executed proposal, its events, and the new proposals it made."""
        reply, notes_receipt = self.follow_up_turn(rec, follow_up, Observer(bus))
        try:
            from .note_session import acknowledge
            acknowledge(self.home.store, self.session, notes_receipt)
        except (Blocked, OSError, ValueError):
            pass  # optional learning index; the reply is kept
        outcome.reply = reply
        try:
            outcome.proposals = self.new_proposals(started)
        except (Blocked, OSError, ValueError, TypeError):
            pass
        self._proposal_events(bus, outcome.proposals)
        bus.emit("turn_finished", text=reply.get("text", ""),
                 stop="waiting_approval" if outcome.proposals else "end_turn", warnings=turn_warnings(reply))

    # -- pick-up: the follow-up of an approval made by `amazonia approve` in another process ----

    def pickable(self):
        """This chat's proposals approved with `amazonia approve` that ran and have no follow-up yet."""
        from .session_registry import predecessor_proposals
        archived = predecessor_proposals(self.home.store, self.session)
        rows = [rec for rec in self.home.store.items("proposals")
                if isinstance(rec, dict) and rec.get("session") == self.session
                and rec.get("approved_via") == "terminal-cli" and rec.get("started_at")
                and rec.get("status") in {"completed", "failed", "needs_reconciliation"}
                and not rec.get("followed_up_by") and not archived.get(rec.get("id"))]
        return sorted(rows, key=lambda r: r.get("started_at") or 0)

    def pick_up(self, bus=None, surface="pickup"):
        """Run the model's follow-up turn for each terminal-cli approval of this chat, once.

        The claim marker is set before the turn, so a second process or call never repeats it, and
        a follow-up that fails is reported in its outcome rather than retried. Returns outcomes."""
        bus = bus or EventBus(self.session)
        outcomes = []
        for rec in self.pickable():
            if not self.actions.claim_follow_up(rec["id"], self.session, surface):
                continue
            status = "executed" if rec["status"] == "completed" else rec["status"]
            outcome = ApprovalOutcome(status, id=rec["id"])
            started = time.time()
            bus.emit("approval_result", id=rec["id"], status=status)
            try:
                self._follow(rec, follow_up_text(rec["id"], status, "terminal-cli"), bus, started, outcome)
            except Exception as exc:  # noqa: BLE001 - the effect is recorded; report, never retry
                self._failed(bus, exc)
                outcome.error = f"{type(exc).__name__}: {str(exc)[:300]}"
            outcomes.append(outcome)
        return outcomes

    def reject(self, rec_id, bus=None):
        result = self.actions.reject(rec_id, self.session)
        (bus or EventBus(self.session)).emit("approval_result", id=rec_id, status="rejected")
        return result
