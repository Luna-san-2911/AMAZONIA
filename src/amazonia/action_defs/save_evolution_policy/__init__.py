"""save_evolution_policy: Save an immutable evolution policy."""

from __future__ import annotations

from ...action_defs.definition import ActionDef, Params, field_names, ANY_TURN
from ...effects import require
from ...storage import PreconditionFailed


def contract() -> dict:
    """Field names come from the dataclass, so they cannot drift from what the handler builds."""
    from ...evolution import EvolutionPolicy

    return {"policy": field_names(EvolutionPolicy)}


def preflight(home, store, p):
    from dataclasses import asdict
    from ...evolution import EvolutionPolicy

    policy = require(lambda: EvolutionPolicy(**p["policy"]))
    old = store.get("evolution_policies", policy.id, {})
    if old and old["policy"] != asdict(policy):
        raise PreconditionFailed("Evolution policy ID is immutable; create a new approved policy")


def dispatch(home, store, action, p):
    from ...evolution import EvolutionPolicy, save_policy

    return save_policy(store, EvolutionPolicy(**p["policy"]))


def prepare(home, store, parameters, session):
    from ...evolution import EvolutionPolicy

    EvolutionPolicy(**parameters["policy"])
    return parameters


ACTION = ActionDef(
    name="save_evolution_policy",
    effect_class="cost",
    never_auto=None,
    requested_by=ANY_TURN,
    contract=contract,
    preflight=preflight,
    dispatch=dispatch,
    params=Params(required=("policy",)),
    prepare=prepare,
)
