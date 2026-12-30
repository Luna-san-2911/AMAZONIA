"""set_visualization: Set visualization preferences."""

from __future__ import annotations

from ...action_defs.definition import ActionDef, Params, Always, ANY_TURN
from ...storage import PreconditionFailed


CONTRACT = {"values": "mapping of preference fields"}


def preflight(home, store, p):
    from ...skills import VISUAL_PREFERENCES

    if not set(p["values"]) <= VISUAL_PREFERENCES:
        raise PreconditionFailed("Unknown visualization preference")


def dispatch(home, store, action, p):
    from ...skills import set_preferences

    return set_preferences(store, p["values"])


ACTION = ActionDef(
    name="set_visualization",
    effect_class="local-write",
    never_auto=None,
    grant_condition=Always("changes only the known plot preferences on Home"),
    requested_by=ANY_TURN,
    contract=CONTRACT,
    preflight=preflight,
    dispatch=dispatch,
    params=Params(required=("values",)),
)
