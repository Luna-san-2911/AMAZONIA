"""authorize_project: Authorize a research project and its immutable grant on a Remote."""

from __future__ import annotations

from ...action_defs.definition import ActionDef, Params, ANY_TURN
from ...action_defs.shared_preflight import refuse
from ...effects import require
from ...storage import PreconditionFailed
from ...tool_errors import ArgumentError


CONTRACT = {
    "grant": "ProjectGrant fields: id, host, objective, workspace, model, pinned biological "
    "method/scope/revision, controller/step resource ceilings, executable + Git project "
    "allowlists, registered input artifacts, project CPU/GPU and reasoning budgets, max five "
    "workers, optional frozen independent QC evaluator and criteria, and an Entire capture "
    "boolean; one terminal y/N authorizes all campaigns within this immutable scope"
}


def summary(p, record):
    rows = []
    g = p["grant"]
    rows += [f"RESEARCH PROJECT-WIDE AUTHORIZATION: {g['id']}",
             f"Scientific objective: {g['objective'][:400]}",
             f"Host/workspace: {g['host']} / {g['workspace']}",
             f"Pinned methodology: {g['method']} ({g['method_revision'][:12]})",
             f"Scope: {g['method_scope'][:360]}",
             f"Model: {g['model']}",
             f"Concurrent campaigns: {g['max_parallel']}; up to five independent projects globally",
             f"Campaign ceiling: {g['max_campaigns']} ; reasoning turns: {g['max_reasoning_turns']}",
             f"Approved TOTAL CPU-minutes: {g['max_cpu_minutes']}",
             f"Approved TOTAL GPU-minutes: {g['max_gpu_minutes']}",
             f"Controller allocation: {g['controller']}",
             f"Per-step ceiling: {g['step_ceiling']}",
             f"Permitted executables: {', '.join(g['permitted_executables']) or 'none'}",
             f"Scoped Git projects: {', '.join(g['code_projects']) or 'none'}",
             f"Registered scientific inputs: {', '.join(g['input_artifacts']) or 'none'}",
             f"Independent QC: {g['qc_validator'] or 'NOT configured; scientific acceptance will be blocked'}",
             ("Local learning: requested, no longer available" if g["auto_learning"] else None),
             f"Entire session capture: {g['entire_capture']}",
             "One trusted terminal y/N authorizes bounded tasks and automatic recovery.",
             "Methodological changes, scope expansion and scientific acceptance require your opinion.",
             "No automatic GitHub PR, push, merge or cross-project publication.",
             f"IMMUTABLE PROJECT FINGERPRINT: {p['fingerprint']}"]
    return [row for row in rows if row is not None]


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

    raw = parameters["grant"]
    if isinstance(raw, dict):
        if raw.get("auto_learning") is True:
            raise ArgumentError("auto_learning", "auto_learning is no longer available for new project grants")
        if raw.get("evaluation_cases"):
            raise ArgumentError("evaluation_cases", "evaluation_cases are no longer available for new project grants")
    grant = ProjectGrant.load(raw)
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
    summary=summary,
    params=Params(required=("grant",), internal=("fingerprint",)),
    prepare=prepare,
)
