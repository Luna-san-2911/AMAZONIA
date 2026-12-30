"""Read-only preconditions of approved actions, checked before the first effect.

Each action's check lives in its folder under `action_defs` (shared ones in
action_defs/shared_preflight.py, which also states the read-only rules); this module is the
view the dispatcher calls. Actions with no local check have no entry.
"""
from __future__ import annotations

from .action_registry import registry

_CHECKS = registry().preflight


def check_preconditions(home, store, action, p):
    check = _CHECKS.get(action)
    if check is not None:
        check(home, store, p)
