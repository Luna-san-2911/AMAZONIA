"""UI-agnostic core of one Home chat turn, shared by the terminal, `amazonia run` and later ACP.

It prepares the prompt, runs the Egin turn, collects the proposals the turn created and
reports all of it as events. It never approves or executes a proposal and it prints nothing:
the terminal loop (chat.py) and the headless run decide what to do with the result.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field

from .action_effects import NEVER_AUTO, effect_class, is_floor
from .events import EventBus, Observer
from .storage import Blocked
from .verification import verification_status


def prepare_prompt(home, agent, session, user, *, verification=verification_status):
    """Record the user turn and build the model prompt with its reviewed reference blocks.

    `verification` is the saved-SSH-check lookup; chat._prepare_prompt passes its own module's
    name for it, which existing tests replace."""
    from .project_memory import session_brief, conversation_project
    from .learning import session_guidance
    from .user_turn import record_user_turn
    record_user_turn(home.store, session, user)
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
    # Static Home guidance is in the system prompt (model_profiles). Only session state that
    # can change between turns rides on the message.
    if verification(home, session):
        prompt += ("\n\n<home-session-state>\nThe current session has a saved SSH check. "
                   "Read inspect_status activity for its evidence.\n</home-session-state>")
    return prompt, memory_receipt, learning_receipt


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


@dataclass
class TurnOutcome:
    """What a finished turn produced, for any surface to render."""
    reply: dict
    memory_receipt: object = None
    learning_receipt: object = None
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

    def run_turn(self, user, bus=None, *, steering_id=None):
        """One user turn. Raises what the turn raises (after an `error` event), so each surface
        keeps its own handling: the terminal prints it, `run` maps it to an exit code."""
        bus = bus or EventBus(self.session)
        started = time.time()
        bus.emit("turn_started", text=user)
        try:
            prompt, memory_receipt, learning_receipt = self.prepare(self.home, self.agent, self.session, user)
            observer = Observer(bus)
            if steering_id is None:
                reply = self.agent.turn(prompt, progress=observer)
            else:
                from .hub import take_steering
                reply = self.agent.turn(prompt, progress=observer, steering_id=steering_id)
                take_steering(self.home.store, self.session, steering_id)
        except Exception as exc:
            from .egin_runtime import TurnBudgetExhausted
            bus.emit("error", message=f"{type(exc).__name__}: {str(exc)[:500]}")
            bus.emit("turn_finished", text="",
                     stop="budget" if isinstance(exc, TurnBudgetExhausted) else "blocked")
            raise
        outcome = TurnOutcome(reply, memory_receipt, learning_receipt)
        try:
            outcome.proposals = self.new_proposals(started)
        except (Blocked, OSError, ValueError, TypeError):
            pass  # the terminal lists pending proposals itself; events are display only
        for rec in outcome.proposals:
            bus.emit("proposal", id=rec["id"], action=rec.get("action"),
                     effect_class=effect_class(rec.get("action")) or "unknown",
                     fingerprint=rec.get("fingerprint", ""),
                     awaiting=awaiting(self.home, self.session, rec))
        bus.emit("turn_finished", text=reply.get("text", ""), stop=outcome.stop)
        return outcome
