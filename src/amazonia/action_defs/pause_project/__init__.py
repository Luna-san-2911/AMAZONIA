"""pause_project: Pause an authorized research project on a Remote."""

from __future__ import annotations

from ...action_defs.definition import ActionDef, Params
from ...action_defs.shared_prepare import remote_project
from ...action_defs.shared_preflight import host_known
from ...action_defs.shared_summary import project_control


CONTRACT = {"host": "registered Remote ID", "project": "authorized research project ID"}


def summary(p, record):
    return project_control(p, record)


def dispatch(home, store, action, p):
    remote = home.remote_factory(home.host(p["host"]))
    return remote.request("project_directive", project=p["project"], directive="pause")


ACTION = ActionDef(
    name="pause_project",
    effect_class="pause",
    never_auto=None,
    contract=CONTRACT,
    preflight=host_known,
    dispatch=dispatch,
    summary=summary,
    params=Params(required=("host", "project")),
    prepare=remote_project,
)
