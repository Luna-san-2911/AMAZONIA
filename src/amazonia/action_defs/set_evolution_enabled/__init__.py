"""set_evolution_enabled: Pause or resume future experiments of an approved evolution policy."""

from __future__ import annotations

from ...action_defs.definition import ActionDef
from ...effects import require
from ...storage import PreconditionFailed, ident


CONTRACT = {
    "policy_id": "immutable approved policy ID",
    "enabled": "true to resume or false to pause future experiments",
}


def preflight(home, store, p):
    record = store.get("evolution_policies", require(ident, p["policy_id"]))
    if type(p["enabled"]) is not bool:
        raise PreconditionFailed("Evolution enable/disable must be an explicit boolean")
    if not record:
        raise PreconditionFailed("Unknown evolution policy")
    if p["enabled"] and not record["policy"]["enabled"]:
        raise PreconditionFailed("An originally disabled policy requires a newly approved policy")


def dispatch(home, store, action, p):
    from ...evolution import set_policy_enabled

    return set_policy_enabled(store, p["policy_id"], p["enabled"])


ACTION = ActionDef(
    name="set_evolution_enabled",
    effect_class="cost",
    never_auto=None,
    contract=CONTRACT,
    preflight=preflight,
    dispatch=dispatch,
)
