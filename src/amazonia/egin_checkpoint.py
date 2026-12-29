"""Durable Egin checkpoint transitions: creation, local recovery, renewal and turn start.

The caller holds checkpoint ownership and has already checked the binding. Nothing here
calls a model or a capability.
"""
from __future__ import annotations

import time
import uuid

from .context_window import prepare_step, switch_scope
from .resume_rules import local_step_recoverable
from .storage import Blocked, digest, ident
from .task_runtime import task_state


def new_checkpoint(binding):
    return {"binding": binding, "id": uuid.uuid4().hex, "status": "idle",
            "messages": [], "events": [], "stats": {}, "inflight": False}


def recover_local_step(owner, state, resume_slice):
    """Release a local step that ended before any recorded effect intent; never replay blindly."""
    if resume_slice:
        raise Blocked("In-flight checkpoint requires interactive reconciliation")
    recorded = owner.store.get("egin_effect_intents", owner.session, {})
    if not owner.local_session or not local_step_recoverable(state, recorded):
        raise Blocked("Interrupted Egin step requires reconciliation; never replay blindly")
    state.update(inflight=False, remaining=max(0, state["remaining"] - 1),
                 last_recovery={"reason": "local_owner_terminated"})
    state.pop("local_inflight_step")
    owner.store.put("egin_sessions", owner.session, state)


def resume_budget(owner, state, *, timeout, max_steps, renew_exhausted, resume_slice):
    """Bound a resumed running turn: a slice, or one owner renewal (Home chat or worker /resume)."""
    if state["status"] != "running":
        raise Blocked("No checkpointed Egin turn to resume")
    if resume_slice:
        now = time.time()
        remaining = state["remaining"]
        expires = state["expires"]
        if remaining == 0 or expires - now < 1:
            remaining, expires = max_steps, now + timeout
        state.update(remaining=min(remaining, max_steps), expires=min(expires, now + timeout))
        owner.store.put("egin_sessions", owner.session, state)
    elif renew_exhausted and (owner.home_chat or getattr(owner, "worker_turn_id", None)) and (
            state["remaining"] == 0 or state["expires"] - time.time() < 1):
        state.update(remaining=max_steps, expires=time.time() + timeout)
        owner.store.put("egin_sessions", owner.session, state)


def start_turn(owner, state, message, *, timeout, max_steps, steering_id, guidance):
    """Open a new running turn; return the message with any route guidance appended.

    ``guidance`` is called only for a Home chat, so the caller decides how it is resolved.
    """
    if state["status"] not in ("idle", "done"):
        raise Blocked("Previous Egin turn is unresolved")
    if owner.home_chat:
        state.setdefault("context_project", getattr(owner, "legacy_focus", ""))
        switch_scope(owner.store, owner.session, state, getattr(owner, "context_project", ""))
        raw = getattr(owner, "user_request", None)
        if text := guidance():
            raw = raw if raw and message.startswith(raw) else message
            message += "\n\n" + text
        if raw and message.startswith(raw):
            state.setdefault("user_inputs", {})[digest(message)] = raw
    state.update(status="running", remaining=max_steps, expires=time.time() + timeout,
                 pending_message=message, turn_event_start=len(state['events']))
    if getattr(owner, "worker_turn_id", None):
        state["worker_turn_id"] = owner.worker_turn_id
    if steering_id is not None:
        state["last_steering_id"] = ident(steering_id)
    return message


def prepare_task(owner, state, message, *, timeout, max_steps, window, observe=None):
    """Start the task record of a new turn; return its first prepared step payload, or None."""
    if message is None and "task" in state:
        return None
    state["task"] = task_state(message or state.get("pending_message") or state["id"],
                               constraints={"max_steps": max_steps, "timeout": timeout},
                               criteria=["reply"])
    # A Home approval follow-up starts from the approved action's outcome (chat_approvals).
    seed = getattr(owner, "prior_execution", None)
    if seed is not None:
        state["task"]["last_execution"] = dict(seed)
    # Reject an oversized new request before replacing the last resumable state.
    prepared = prepare_step(owner.store, owner.session, state, window, owner.instructions, observe=observe)
    owner.store.put("egin_sessions", owner.session, state)
    return prepared
