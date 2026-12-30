"""authorize_project: Authorize a research project and its immutable grant on a Remote."""

from __future__ import annotations

from ...action_defs.definition import ActionDef
from ...action_defs.shared_preflight import refuse
from ...effects import require
from ...storage import PreconditionFailed


CONTRACT = {
    "grant": "ProjectGrant fields: id, host, objective, workspace, model, pinned biological "
    "method/scope/revision, controller/step resource ceilings, executable + Git project "
    "allowlists, registered input artifacts, project CPU/GPU and reasoning budgets, max five "
    "workers, optional frozen independent QC evaluator/cases, explicit automatic learning "
    "and Entire capture booleans; one terminal y/N authorizes all campaigns within this "
    "immutable scope"
}


def preflight(home, store, p):
    from ...project_authorization import ProjectGrant, authorization_conflict

    grant = require(ProjectGrant.load, p["grant"])
    if grant.fingerprint != p["fingerprint"]:
        raise PreconditionFailed("Project authorization fingerprint mismatch")
    require(home.host, grant.host)
    refuse(authorization_conflict(store, grant, p["fingerprint"]))


def dispatch(home, store, action, p):
    from ...project_authorization import ProjectGrant

    return home.authorize_project(ProjectGrant.load(p["grant"]), p["fingerprint"])


ACTION = ActionDef(
    name="authorize_project",
    effect_class="cluster",
    never_auto=None,
    contract=CONTRACT,
    preflight=preflight,
    dispatch=dispatch,
)
