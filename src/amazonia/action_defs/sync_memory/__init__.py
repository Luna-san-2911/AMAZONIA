"""sync_memory: Sync memory from a Remote for authorized projects."""

from __future__ import annotations

from ...action_defs.definition import ActionDef, Params
from ...action_defs.shared_preflight import host_known


CONTRACT = {"host": "id", "projects": ["authorized project IDs"]}


def dispatch(home, store, action, p):
    return home.sync(p["host"], allowed_projects=set(p["projects"]))


ACTION = ActionDef(
    name="sync_memory",
    effect_class="remote-maintenance",
    never_auto=None,
    contract=CONTRACT,
    preflight=host_known,
    dispatch=dispatch,
    params=Params(required=("host", "projects")),
)
