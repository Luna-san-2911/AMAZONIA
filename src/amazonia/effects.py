"""Decide whether an approved dispatch stopped before its first effect.

Actions opens a ledger for each fresh execution. The dispatcher opens one checks region
before any handler code runs; action_preflight.py fills it with read-only checks. A
PreconditionFailed is a no-effect failure only when it escapes that first region while
no effect has been marked.

The claim rests on the checks being read-only. tests/r38/test_r38_preflight_readonly.py
exercises each check on one passing and one failing parameter set under an audit hook;
branches it does not reach are covered only by review. The ledger is only a backstop:
Store writes, the subprocess runner and Remote.request mark effects; Remote._ssh session
commands, locks, mkdir, unlink, urllib, sqlite and third-party subprocesses do not.
Every other raise, including a PreconditionFailed from a later region or after a marked
effect, still reconciles.
"""
from __future__ import annotations

import contextlib
import json

from .storage import EFFECT_LEDGER, Blocked, PreconditionFailed


class Ledger:
    __slots__ = ("effects", "regions", "open", "clean", "reading")

    def __init__(self):
        self.effects, self.regions, self.open, self.clean, self.reading = 0, 0, False, None, False


@contextlib.contextmanager
def effect_ledger():
    """Track one approved dispatch in this context; threads it starts are not tracked."""
    ledger = Ledger()
    token = EFFECT_LEDGER.set(ledger)
    try:
        yield ledger
    finally:
        EFFECT_LEDGER.reset(token)


@contextlib.contextmanager
def checks_region():
    """A region of read-only checks: no writes, locks, processes, sockets or Remote calls.

    Only the first region of a dispatch can establish a no-effect failure, and only
    while no effect has been marked. A nested region belongs to the enclosing one.
    """
    ledger = EFFECT_LEDGER.get()
    if ledger is None or ledger.open:
        yield
        return
    ledger.regions += 1
    first = ledger.regions == 1 and ledger.effects == 0
    ledger.open = True
    try:
        yield
    except PreconditionFailed as exc:
        if first and ledger.effects == 0:
            ledger.clean = exc
        raise
    finally:
        ledger.open = False


@contextlib.contextmanager
def reads():
    """Audited read-only code (e.g. `git diff`, `git rev-parse`): its processes are not effects.

    Only for call sites reviewed as reads; any other effect inside raises ReadOnlyViolation. Used by
    worker_continuation.before_worktree so a refusal there can be a no-effect failure.
    """
    ledger = EFFECT_LEDGER.get()
    if ledger is None or ledger.reading:
        yield
        return
    ledger.reading = True
    try:
        yield
    finally:
        ledger.reading = False


def refusal(exc) -> PreconditionFailed:
    """A handler's refusal after reads only: a no-effect failure while nothing is marked.

    Outside a ledger, or once any effect was marked, it is an ordinary Blocked that reconciles.
    """
    failure = PreconditionFailed(str(exc)[:2000] or type(exc).__name__)
    failure.details = dict(getattr(exc, "details", {}) or {})
    ledger = EFFECT_LEDGER.get()
    if ledger is not None and ledger.effects == 0 and not ledger.open:
        ledger.clean = failure
    return failure


def no_effect(ledger, exc) -> bool:
    """True only for the exact precondition failure the first clean region recorded."""
    return (ledger is not None and isinstance(exc, PreconditionFailed)
            and ledger.clean is exc and ledger.effects == 0)


def require(check, *args, **kwargs):
    """Run a read-only lookup in a checks region; its refusal becomes a precondition failure."""
    try:
        return check(*args, **kwargs)
    except PreconditionFailed:
        raise
    except (json.JSONDecodeError, UnicodeDecodeError):
        # A corrupt record is not a precondition the user can correct; it reconciles.
        raise
    except (Blocked, ValueError) as exc:
        # Blocked includes ToolError. Keep the curated message; anything else reconciles.
        failure = PreconditionFailed(str(exc)[:2000] or type(exc).__name__)
        from .tool_errors import ToolError
        if isinstance(exc, ToolError):
            failure.details = dict(exc.details)  # a ToolError's curated field and next calls
        raise failure from exc
