"""search_literature: Run one public literature query."""

from __future__ import annotations

from ...action_defs.definition import ActionDef, Params
from ...action_defs.shared_preflight import search_query


CONTRACT = {"query": "public query", "limit": "1-20"}


def dispatch(home, store, action, p):
    from ...scout import search_literature

    return search_literature(**p)


ACTION = ActionDef(
    name="search_literature",
    effect_class="egress-query",
    never_auto=None,
    contract=CONTRACT,
    preflight=search_query("literature"),
    dispatch=dispatch,
    params=Params(required=("query",), optional=("limit",)),
)
