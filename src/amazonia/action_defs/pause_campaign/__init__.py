"""pause_campaign: Pause a campaign on a Remote."""

from __future__ import annotations

from ...action_defs.definition import ActionDef, Params
from ...action_defs.shared_preflight import host_known
from ...action_defs.shared_summary import campaign_control


CONTRACT = {"host": "id", "id": "campaign"}


def summary(p, record):
    return campaign_control(p, record)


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
    summary=summary,
    params=Params(required=("host", "id")),
)
