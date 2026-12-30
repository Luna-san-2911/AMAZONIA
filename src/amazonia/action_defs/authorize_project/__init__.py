"""authorize_project: Authorize a research project and its immutable grant on a Remote."""

from __future__ import annotations

from ...action_defs.definition import ActionDef, Params, ANY_TURN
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


def prepare(home, store, parameters, session):
    from ...project_authorization import ACTIVE, ProjectGrant

    grant = ProjectGrant.load(parameters["grant"])
    home.host(grant.host)
    local = store.get("autonomous_home_projects", grant.id)
    if local and local["fingerprint"] != grant.fingerprint:
        raise PreconditionFailed("Project authorization changed; request a new project ID")
    if (
        not local
        and len([r for r in store.items("autonomous_home_projects") if r.get("status") in ACTIVE]) >= 5
    ):
        raise PreconditionFailed("Maximum five concurrent project authorizations")
    return {"grant": grant.record(), "fingerprint": grant.fingerprint}


ACTION = ActionDef(
    name="authorize_project",
    effect_class="cluster",
    never_auto=None,
    requested_by=ANY_TURN,
    contract=CONTRACT,
    preflight=preflight,
    dispatch=dispatch,
    params=Params(required=("grant",), internal=("fingerprint",)),
    prepare=prepare,
)
