"""install_software: Install a normalized software recipe on Home."""

from __future__ import annotations

from ...action_defs.definition import ActionDef, Params, ANY_TURN
from ...effects import require


CONTRACT = {"recipe": "normalized software_plan recipe; Home only"}


def preflight(home, store, p):
    from ...software import normalize

    require(normalize, p["recipe"])


def dispatch(home, store, action, p):
    from ...software import install

    return install(store, p["recipe"])


def prepare(home, store, parameters, session):
    from ...software import normalize

    return {"recipe": normalize(parameters["recipe"])}


ACTION = ActionDef(
    name="install_software",
    effect_class="local-exec",
    never_auto=None,
    requested_by=ANY_TURN,
    contract=CONTRACT,
    preflight=preflight,
    dispatch=dispatch,
    params=Params(required=("recipe",)),
    prepare=prepare,
)
