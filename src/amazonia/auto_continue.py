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



def declare_command(model, limits):
    """The exact terminal command that would cover these limits on this route."""
    selection = model if isinstance(model, str) and not model.startswith("byok:") else "<this chat's model selection>"
    return (f"amazonia covered-route declare {selection} --max-steps {limits.slices} "
            f"--max-hours {math.ceil(limits.hours)}")


def allowed(store, model, limits):
    """(ok, reason): a free local route, or a current declaration whose caps cover the limits.

    Each slice counts as one of the declaration's steps, so a declaration of N steps covers at most
    N slices. Anything else is refused with the command that would permit it.
    """
    if covered_routes.free_route(model):
        return True, "free local route"
    declared = covered_routes.declaration(store, model)
    if declared is None:
        return False, ("This route is not free and has no covered-route declaration, so it cannot continue "
                       "automatically. To allow it, run in a terminal: " + declare_command(model, limits))
    if limits.slices > declared["max_steps"] or math.ceil(limits.hours) > declared["max_hours"]:
        return False, ("The covered-route declaration ("
                       + covered_routes.caps_text(declared["max_steps"], declared["max_hours"])
                       + ") is below these continuation limits. To cover them, run in a terminal: "
                       + declare_command(model, limits))
    return True, "covered route " + declared["model"]


def slice_usage(store, session):
    """Continuation slices run in this session so far; 0 when none or the record is unreadable."""
    try:
        used = (store.get(USAGE, session) or {}).get("slices", 0)
        return used if type(used) is int and used >= 0 else 0
    except Exception:  # noqa: BLE001 - the ledger must never fail on usage
        return 0


def _emit(bus, kind, **fields):
    if bus is not None:
        bus.emit(kind, **fields)  # EventBus.emit never raises into a turn


def _count(store, session):
    if store is None or not session:
        return
    with store.transaction(USAGE):
        store.put(USAGE, session, {"slices": slice_usage(store, session) + 1})


def run(turn, limits, *, bus=None, clock=time.time, should_stop=lambda: False, route=None,
        pending=None, store=None, session=""):
    """Run `turn()` slice after slice; return (final reply or None, reason, slices used).

    `turn` runs one bounded slice and returns the reply, or raises TurnBudgetExhausted when the
    slice ended with the turn unfinished. `route()` returns (ok, reason) and is asked before every
    slice; `pending()` says whether a proposal now waits for approval. Reasons: done, cancelled,
    slices, hours, route, pending_proposal, blocked. Blocked (an uncertain effect, a refused tool)
    never retries: the caller reconciles first. Other exceptions propagate.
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
                return None, "route", used
        _emit(bus, "turn_started")
        try:
            reply = turn()
        except TurnBudgetExhausted:
            used += 1
            _count(store, session)
            last = "budget"
            _emit(bus, "slice_ended", reason=last)
        except (Blocked, ToolError) as exc:
            used += 1
            _count(store, session)
            _emit(bus, "slice_ended", reason="blocked")
            _emit(bus, "error", message=f"{type(exc).__name__}: {str(exc)[:500]}")
            return None, "blocked", used
        else:
            used += 1
            _count(store, session)
            _emit(bus, "slice_ended", reason="done")
            return reply, "done", used
        if pending is not None and pending():
            return None, "pending_proposal", used
