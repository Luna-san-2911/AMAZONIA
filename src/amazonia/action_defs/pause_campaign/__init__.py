"""pause_campaign: Pause a campaign on a Remote."""

from __future__ import annotations

from ...action_defs.definition import ActionDef, Params
from ...action_defs.shared_preflight import host_known


CONTRACT = {"host": "id", "id": "campaign"}


def dispatch(home, store, action, p):
    remote = home.remote_factory(home.host(p["host"]))
    return remote.request("pause", id=p["id"])


ACTION = ActionDef(
    name="pause_campaign",
    effect_class="pause",
    never_auto=None,
    contract=CONTRACT,
    preflight=host_known,
    dispatch=dispatch,
    params=Params(required=("host", "id")),
)
