"""resume_campaign: Resume a paused campaign on a Remote."""

from __future__ import annotations

from ...action_defs.definition import ActionDef, Params, ANY_TURN, Memory
from ...action_defs.shared_memory import delegation_scope
from ...action_defs.shared_preflight import host_known
from ...action_defs.shared_summary import campaign_control
from ...action_defs.shared_outcome import scheduled


CONTRACT = {"host": "id", "id": "campaign"}


def summary(p, record):
    return campaign_control(p, record)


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
    summary=summary,
    params=Params(required=("host", "id")),
    assess=scheduled("campaign"),
    memory=Memory(scope=delegation_scope, event=("campaign", "submitted"), failure_kind="campaign"),
)
