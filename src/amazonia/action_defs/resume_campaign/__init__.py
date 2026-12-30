"""resume_campaign: Resume a paused campaign on a Remote."""

from __future__ import annotations

from ...action_defs.definition import ActionDef, Params, ANY_TURN
from ...action_defs.shared_preflight import host_known


CONTRACT = {"host": "id", "id": "campaign"}


def dispatch(home, store, action, p):
    remote = home.remote_factory(home.host(p["host"]))
    return remote.request("resume", id=p["id"])


ACTION = ActionDef(
    name="resume_campaign",
    effect_class="cluster",
    never_auto=None,
    requested_by=ANY_TURN,
    contract=CONTRACT,
    preflight=host_known,
    dispatch=dispatch,
    params=Params(required=("host", "id")),
)
