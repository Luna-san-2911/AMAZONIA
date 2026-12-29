"""Automatic continuation of a Home turn across bounded slices (R40 P4): policy and loop, no UI.

A turn that spends its step or time budget leaves a checkpoint (TurnBudgetExhausted). A person
continues it with /resume; this module continues it for them, within limits only the trusted
terminal sets, and only on a route that costs nothing or is covered by a terminal declaration.
Surfaces (chat, headless, ACP) wire it in; they pass a closure that runs one slice with the full
interactive capabilities (`agent.turn(None, renew_exhausted=True, progress=...)`, as /resume does).

- `ContinuationLimits` and `default_limits` (kept in autonomy.py beside the other terminal-installed
  records): the default set by `amazonia autonomy continue`, with an expiry like a grant. Never
  settable from chat or by the model: nothing the model can call writes the collection.
- `allowed`: free local route, or a current covered-route declaration whose caps cover the limits.
- `run`: slice loop; stops on done, a new pending proposal, limits, Blocked (which includes an
  uncertain effect that must be reconciled first), cancellation, or a route that stopped being allowed.
- Slice usage is stored per session (`slice_usage`), which task_ledger shows as `slices`.
"""
from __future__ import annotations

import math
import time

from . import covered_routes
from .autonomy import (ALL, LIMITS, ContinuationLimits, default_limits, revoke_default,  # noqa: F401
                       set_default, shown)
from .egin_runtime import TurnBudgetExhausted
from .storage import Blocked
from .task_ledger import USAGE
from .tool_errors import ToolError



STEPS_PER_SLICE = 30  # agent.turn's default max_steps: the most model steps one slice can take


def declare_command(model, limits, steps_per_slice=STEPS_PER_SLICE):
    """The exact terminal command that would cover these limits on this route."""
    selection = model if isinstance(model, str) and not model.startswith("byok:") else "<this chat's model selection>"
    return (f"amazonia covered-route declare {selection} --max-steps {limits.slices * steps_per_slice} "
            f"--max-hours {math.ceil(limits.hours)}")


def allowed(store, model, limits, *, steps_per_slice=STEPS_PER_SLICE):
    """(ok, reason): a free local route, or a current declaration whose caps cover the limits.

    A declaration caps MODEL STEPS (the turn queue spends one per tick) while a slice runs up to
    `steps_per_slice` of them, so the limits need slices * steps_per_slice <= the declared steps.
    Anything else is refused with the command that would permit it.
    """
    if covered_routes.free_route(model):
        return True, "free local route"
    declared = covered_routes.declaration(store, model)
    command = declare_command(model, limits, steps_per_slice)
    if declared is None:
        return False, ("This route is not free and has no covered-route declaration, so it cannot continue "
                       "automatically. To allow it, run in a terminal: " + command)
    if (limits.slices * steps_per_slice > declared["max_steps"]
            or math.ceil(limits.hours) > declared["max_hours"]):
        return False, ("The covered-route declaration ("
                       + covered_routes.caps_text(declared["max_steps"], declared["max_hours"])
                       + f") is below these continuation limits ({limits.slices} slices of up to "
                       f"{steps_per_slice} steps). To cover them, run in a terminal: " + command)
    return True, "covered route " + declared["model"]


def step_cap(store, model):
    """The declared model-step cap of a paid route, or None on a free route."""
    if covered_routes.free_route(model):
        return None
    declared = covered_routes.declaration(store, model)
    return declared["max_steps"] if declared else 0


def _usage(store, session):
    try:
        row = store.get(USAGE, session) or {}
    except Exception:  # noqa: BLE001 - the ledger must never fail on usage
        return {}
    return row if isinstance(row, dict) else {}


def step_usage(store, session):
    """Model steps charged to this session's continuation slices (upper bound per slice)."""
    used = _usage(store, session).get("steps", 0)
    return used if type(used) is int and used >= 0 else 0


def slice_usage(store, session):
    """Continuation slices run in this session so far; 0 when none or the record is unreadable."""
    used = _usage(store, session).get("slices", 0)
    return used if type(used) is int and used >= 0 else 0


def _emit(bus, kind, **fields):
    if bus is not None:
        bus.emit(kind, **fields)  # EventBus.emit never raises into a turn


def _count(store, session, steps=0):
    if store is None or not session:
        return
    with store.transaction(USAGE):
        store.put(USAGE, session, {"slices": slice_usage(store, session) + 1,
                                   "steps": step_usage(store, session) + steps})


def run(turn, limits, *, bus=None, clock=time.time, should_stop=lambda: False, route=None,
        pending=None, store=None, session="", steps_per_slice=STEPS_PER_SLICE, cap=None, announce=None):
    """Run `turn()` slice after slice; return (final reply or None, reason, slices used).

    `turn` runs one bounded slice and returns the reply, or raises TurnBudgetExhausted when the
    slice ended with the turn unfinished. `route()` returns (ok, reason) and is asked before every
    slice; `pending()` says whether a proposal now waits for approval. Reasons: done, cancelled,
    slices, hours, steps, route, pending_proposal, blocked. Blocked (an uncertain effect, a refused tool)
    never retries: the caller reconciles first. Other exceptions propagate.

    `cap` is the declared model-step cap of a paid route (None: free). Each slice is charged
    `steps_per_slice` steps, the most it can take, because a slice that ends on its budget used
    them all; the loop stops with "steps" before a slice that would pass the cap.
    `announce(k, n)` is called before slice k of at most n.
    """
    started, used, last = clock(), 0, ""
    while True:
        if should_stop():
            return None, "cancelled", used
        if used >= limits.slices:
            return None, "slices", used
        if clock() - started >= limits.hours * 3600:
            return None, "hours", used
        if cap is not None and step_usage(store, session) + steps_per_slice > cap:
            _emit(bus, "error", message="The declared model-step cap is spent.")
            return None, "steps", used
        if route is not None:
            ok, why = route()
            if not ok:
                _emit(bus, "error", message=why)
                return None, "route", used
        if announce is not None:
            announce(used + 1, limits.slices)
        _emit(bus, "turn_started")
        try:
            reply = turn()
        except TurnBudgetExhausted:
            used += 1
            _count(store, session, steps_per_slice)
            last = "budget"
            _emit(bus, "slice_ended", reason=last)
        except (Blocked, ToolError) as exc:
            used += 1
            _count(store, session, steps_per_slice)
            _emit(bus, "slice_ended", reason="blocked")
            _emit(bus, "error", message=f"{type(exc).__name__}: {str(exc)[:500]}")
            return None, "blocked", used
        else:
            used += 1
            _count(store, session, steps_per_slice)
            _emit(bus, "slice_ended", reason="done")
            return reply, "done", used
        if pending is not None and pending():
            return None, "pending_proposal", used


def continue_turn(agent, limits, *, store, session, model, bus=None, should_stop=lambda: False,
                  steps_per_slice=STEPS_PER_SLICE, announce=None, clock=None):
    """Continue an exhausted turn slice by slice on this surface; returns run's (reply, reason, used).

    Each slice is exactly what /resume runs (`agent.turn(None, renew_exhausted=True)`), the route
    is re-checked before every slice, and a proposal created since the continuation started ends
    it so the owner decides before anything else runs.
    """
    from .events import EventBus, Observer
    bus = bus or EventBus(session)
    clock = clock or (lambda: time.time())  # looked up per call so tests can move time
    started = clock()

    def pending():
        return any(isinstance(r, dict) and r.get("session") == session and r.get("status") == "pending"
                   and (r.get("created_at") or 0) >= started for r in store.items("proposals"))

    return run(lambda: agent.turn(None, renew_exhausted=True, progress=Observer(bus)), limits, bus=bus,
               clock=clock, should_stop=should_stop,
               route=lambda: allowed(store, model, limits, steps_per_slice=steps_per_slice),
               pending=pending, store=store, session=session, steps_per_slice=steps_per_slice,
               cap=step_cap(store, model), announce=announce)


def stop_text(reason, store, model, limits, steps_per_slice=STEPS_PER_SLICE):
    """One line for the owner saying why continuation stopped and the terminal command that moves it."""
    return {"slices": "The continuation limits are spent (slices). Type /continue N [HOURS] to go on.",
            "hours": "The continuation limits are spent (hours). Type /continue N [HOURS] to go on.",
            "steps": "The declared model-step cap is spent. To raise it, run in a terminal: "
            + declare_command(model, limits, steps_per_slice),
            "pending_proposal": "A proposal now waits for approval; approve or reject it first.",
            "blocked": "A tool was refused; check /work before continuing.",
            "route": allowed(store, model, limits, steps_per_slice=steps_per_slice)[1]}.get(reason, "")


def status(store, session, model):
    """The `continuation` and `ledger` parts of inspect_status overview: result content only.

    `continuation` is the default limits for this session (or null) and whether the route allows
    them, with the reason; `ledger` is task_ledger's bounded view of this session's checkpoint.
    Never raises: a status read must not fail on a missing or unreadable record.
    """
    from .task_ledger import ledger
    limits = default_limits(store, session)
    continuation = None
    if limits is not None:
        try:
            ok, why = allowed(store, model, limits)
        except Exception as exc:  # noqa: BLE001
            ok, why = False, f"route unreadable: {type(exc).__name__}"
        continuation = {"slices": limits.slices, "hours": limits.hours, "steps_per_slice": STEPS_PER_SLICE,
                        "slices_used": slice_usage(store, session), "allowed": ok, "reason": why}
    try:
        from .chat_banner import checkpoint_key
        state = store.get("egin_sessions", checkpoint_key(store, session)) or {}
        found = ledger(state, store, session)
    except Exception:  # noqa: BLE001
        found = ledger({}, store, session)
    return {"continuation": continuation, "ledger": found}
