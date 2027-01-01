"""Automatic continuation of a Home turn across bounded slices: policy and loop, no UI.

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
- Slice usage is stored per session and read through continuation_view (`slice_usage`), which
  task_ledger shows as `slices`.
"""
from __future__ import annotations

import math
import time
from functools import partial

from . import covered_routes
from .autonomy import default_limits
from .continuation_view import STEPS_PER_SLICE, slice_usage, step_usage
from .egin_runtime import TurnBudgetExhausted
from .storage import Blocked
from .task_ledger import USAGE
from .tool_errors import ToolError
from .provider_errors import ProviderRefused


class ContinuationReason(str):
    """String-compatible stop reason with an optional sanitized provider refusal.

    Existing callers can compare this value with ``"blocked"``. Frontends that need to
    render a final provider response can inspect ``provider_error`` and its ``as_dict()``.
    """

    def __new__(cls, value, provider_error=None, denial_message=None):
        result = super().__new__(cls, value)
        result.provider_error = provider_error
        result.denial_message = denial_message
        return result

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


def route_status(store, model):
    """Read eligibility for the route bound to an interactive capability set."""
    return partial(allowed, store, model)


def step_cap(store, model):
    """The declared model-step cap of a paid route, or None on a free route."""
    if covered_routes.free_route(model):
        return None
    declared = covered_routes.declaration(store, model)
    return declared["max_steps"] if declared else 0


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
        if route is not None:
            ok, why = route()
            if not ok:
                _emit(bus, "error", message=why)
                return None, ContinuationReason("route", denial_message=why), used
        current_cap = cap() if callable(cap) else cap
        if current_cap is not None and step_usage(store, session) + steps_per_slice > current_cap:
            _emit(bus, "error", message="The declared model-step cap is spent.")
            return None, "steps", used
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
            fields = {"message": str(exc)[:1000] if isinstance(exc, ProviderRefused)
                      else f"{type(exc).__name__}: {str(exc)[:500]}"}
            if isinstance(exc, ProviderRefused):
                fields["http_status"] = exc.http_status
            _emit(bus, "error", **fields)
            return None, ContinuationReason("blocked", exc if isinstance(exc, ProviderRefused) else None), used
        except (OSError, KeyError, TypeError, ValueError) as exc:
            from .events import GrammarError
            if isinstance(exc, GrammarError):
                raise
            used += 1
            _count(store, session, steps_per_slice)
            _emit(bus, "slice_ended", reason="blocked")
            _emit(bus, "error", message=f"{type(exc).__name__}: {str(exc)[:500]}")
            raise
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

    candidate_context = getattr(agent, "_live_candidate_context", None)
    held = getattr(candidate_context, "held", None)
    if not callable(held) or not held():
        candidate_context = None

    def resume():
        kwargs = {"candidate_context": candidate_context} if candidate_context is not None else {}
        return agent.turn(None, renew_exhausted=True, progress=Observer(bus), **kwargs)

    try:
        return run(resume, limits, bus=bus, clock=clock, should_stop=should_stop,
                   route=lambda: allowed(store, model, limits, steps_per_slice=steps_per_slice),
                   pending=pending, store=store, session=session, steps_per_slice=steps_per_slice,
                   cap=lambda: step_cap(store, model), announce=announce)
    finally:
        if candidate_context is not None and getattr(agent, "_live_candidate_context", None) is candidate_context:
            from .candidate_guard import clear_live_context
            clear_live_context(agent, candidate_context)


def stop_text(reason, store, model, limits, steps_per_slice=STEPS_PER_SLICE):
    """One line for the owner saying why continuation stopped and the terminal command that moves it."""
    provider_error = getattr(reason, "provider_error", None)
    if provider_error is not None:
        return str(provider_error)
    denial_message = getattr(reason, "denial_message", None)
    if denial_message is not None:
        return denial_message
    return {"slices": "The continuation limits are spent (slices). Type /continue N [HOURS] to go on.",
            "hours": "The continuation limits are spent (hours). Type /continue N [HOURS] to go on.",
            "steps": "The declared model-step cap is spent. To raise it, run in a terminal: "
            + declare_command(model, limits, steps_per_slice),
            "pending_proposal": "A proposal now waits for approval; approve or reject it first.",
            "blocked": "A tool was refused; check /work before continuing.",
            "route": "This route is no longer eligible for automatic continuation."}.get(reason, "")
