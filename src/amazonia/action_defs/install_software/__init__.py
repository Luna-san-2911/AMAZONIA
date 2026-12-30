"""install_software: Install a normalized software recipe on Home."""

from __future__ import annotations

from ...action_defs.definition import ActionDef
from ...effects import require


CONTRACT = {"recipe": "normalized software_plan recipe; Home only"}


def preflight(home, store, p):
    from ...software import normalize

    require(normalize, p["recipe"])


def dispatch(home, store, action, p):
    from ...software import install

    return install(store, p["recipe"])


ACTION = ActionDef(
    name="install_software",
    effect_class="local-exec",
    never_auto=None,
    contract=CONTRACT,
    preflight=preflight,
    dispatch=dispatch,
)
