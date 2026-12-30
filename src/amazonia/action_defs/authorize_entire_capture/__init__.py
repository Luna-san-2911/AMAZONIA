"""authorize_entire_capture: Allow or revoke local-only Egin session capture for a project."""

from __future__ import annotations

from ...action_defs.definition import ActionDef, Params, ANY_TURN, Untracked
from ...tool_errors import ArgumentError
from ...storage import PreconditionFailed, ident


CONTRACT = {
    "project": "registered Git project ID",
    "enabled": "explicit boolean for local-only Egin session capture",
}


def summary(p, record):
    rows = []
    rows += [f"Git project: {p['project']}",
             f"Entire local session capture: {p['enabled']}",
             "Requires explicit Entire hooks and manual checkpoint upload policy.",
             "Transcripts may contain sensitive data. No automatic publication."]
    return rows


def dispatch(home, store, action, p):
    project = ident(p["project"])
    store.put(
        "entire_capture_permissions",
        project,
        {"enabled": p["enabled"], "scope": "local Git coding sessions only"},
    )
    return {
        "project": project,
        "enabled": p["enabled"],
        "note": "Entire agent hooks and manual checkpoint policy must be enabled separately",
    }


def prepare(home, store, parameters, session):
    if type(parameters["enabled"]) is not bool:
        raise ArgumentError("enabled", "Explicit per-Git-project Entire capture permission required")
    if not store.get("projects", ident(parameters["project"])):
        raise PreconditionFailed("Register the Git repository before enabling Entire capture")
    return parameters


ACTION = ActionDef(
    name="authorize_entire_capture",
    effect_class="publish-credentials",
    never_auto=None,
    requested_by=ANY_TURN,
    contract=CONTRACT,
    preflight=None,
    dispatch=dispatch,
    summary=summary,
    params=Params(required=("project", "enabled")),
    prepare=prepare,
    memory=Untracked("a capture permission is a setting, not a research result"),
)
