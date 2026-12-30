"""authorize_entire_review: Allow or revoke read-only Trail review for a project."""

from __future__ import annotations

from ...action_defs.definition import ActionDef, Params, ANY_TURN, Untracked
from ...tool_errors import ArgumentError
from ...storage import PreconditionFailed, ident


CONTRACT = {
    "project": "registered Git project",
    "enabled": "true for read-only Trail review; false to revoke",
}


def summary(p, record):
    rows = []
    rows += [f"Project: {p['project']}",
             "Read-only Entire Trail and findings access: " +
             ("ENABLED; may expose development discussions to Core"
              if p['enabled'] else "DISABLED"),
             "Global Entire activity and unrelated projects remain inaccessible."]
    return rows


def dispatch(home, store, action, p):
    key = ident(p["project"])
    with store.transaction("entire-review"):
        store.put(
            "entire_review_permissions",
            key,
            {"enabled": p["enabled"], "scope": "single_project_trail_and_findings"},
        )
    return {"project": key, "enabled": p["enabled"]}


def prepare(home, store, parameters, session):
    if not store.get("projects", ident(parameters["project"])):
        raise PreconditionFailed("Register this Git project before authorizing Entire review")
    if type(parameters["enabled"]) is not bool:
        raise ArgumentError("enabled", "Entire review approval must explicitly enable or disable access")
    return parameters


ACTION = ActionDef(
    name="authorize_entire_review",
    effect_class="publish-credentials",
    never_auto=None,
    requested_by=ANY_TURN,
    contract=CONTRACT,
    preflight=None,
    dispatch=dispatch,
    summary=summary,
    params=Params(required=("project", "enabled")),
    prepare=prepare,
    memory=Untracked("a review permission is a setting, not a research result"),
)
