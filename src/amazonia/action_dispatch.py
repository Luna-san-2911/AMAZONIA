"""Execute a previously fingerprint-approved operation.

This module has NO model-facing tools. The Actions control plane alone checks
trusted terminal approval and persists outcomes before calling this dispatcher.
The handler of each action lives in its folder under `action_defs`; this module is the
view that runs the preflight checks and then the handler.
"""
from __future__ import annotations

from .action_preflight import check_preconditions
from .action_registry import registry
from .effects import checks_region
from .storage import Blocked

# Only the trusted approval path can invoke these handlers. The schema reader derives the
# action list from the same registry, so an action cannot be listed without a handler.
_HANDLERS = registry().dispatch
ACTIONS = frozenset(registry().names)


def dispatch_action(home, store, action, p):
    handler = _HANDLERS.get(action)
    if handler is None:
        raise Blocked("Action not implemented")
    # Always open the dispatch's first checks region, even with no checks, so that
    # no region inside a handler can claim "no effect" (effects.py).
    with checks_region():
        check_preconditions(home, store, action, p)
    return handler(home, store, action, p)
