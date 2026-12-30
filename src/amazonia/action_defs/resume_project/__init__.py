"""resume_project: Resume a paused research project on a Remote."""

from __future__ import annotations

from ...action_defs.definition import ActionDef, Params
from ...action_defs.shared_prepare import remote_project
from ...action_defs.shared_preflight import host_known


CONTRACT = {"host": "registered Remote ID", "project": "same unchanged approved grant"}


def dispatch(home, store, action, p):
    remote = home.remote_factory(home.host(p["host"]))
    return remote.request("project_directive", project=p["project"], directive="resume")


ACTION = ActionDef(
    name="resume_project",
    effect_class="cluster",
    never_auto=None,
    contract=CONTRACT,
    preflight=host_known,
    dispatch=dispatch,
    params=Params(required=("host", "project")),
    prepare=remote_project,
)
