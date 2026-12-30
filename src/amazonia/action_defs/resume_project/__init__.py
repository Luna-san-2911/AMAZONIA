"""resume_project: Resume a paused research project on a Remote."""

from __future__ import annotations

from ...action_defs.definition import ActionDef, Params, ANY_TURN, Untracked
from ...action_defs.shared_prepare import remote_project
from ...action_defs.shared_preflight import host_known
from ...action_defs.shared_summary import project_control


CONTRACT = {"host": "registered Remote ID", "project": "same unchanged approved grant"}


def summary(p, record):
    return project_control(p, record)


def dispatch(home, store, action, p):
    remote = home.remote_factory(home.host(p["host"]))
    return remote.request("project_directive", project=p["project"], directive="resume")


ACTION = ActionDef(
    name="resume_project",
    effect_class="cluster",
    never_auto=None,
    requested_by=ANY_TURN,
    contract=CONTRACT,
    preflight=host_known,
    dispatch=dispatch,
    summary=summary,
    params=Params(required=("host", "project")),
    prepare=remote_project,
    memory=Untracked("the Remote project records its own resume"),
)
