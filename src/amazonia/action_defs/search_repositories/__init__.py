"""search_repositories: Run one public repository query."""

from __future__ import annotations

from ...action_defs.definition import ActionDef, Params, ANY_TURN
from ...grant_conditions import public_egress
from ...action_defs.shared_preflight import search_query


CONTRACT = {"query": "public query", "limit": "1-20"}


def dispatch(home, store, action, p):
    from ...scout import search_repositories

    return search_repositories(**p)


ACTION = ActionDef(
    name="search_repositories",
    effect_class="egress-query",
    never_auto=None,
    grant_condition=public_egress,
    requested_by=ANY_TURN,
    contract=CONTRACT,
    preflight=search_query("repositories"),
    dispatch=dispatch,
    params=Params(required=("query",), optional=("limit",)),
)
