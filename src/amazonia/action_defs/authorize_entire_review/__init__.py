"""authorize_entire_review: Allow or revoke read-only Trail review for a project."""

from __future__ import annotations

from ...action_defs.definition import ActionDef
from ...storage import ident


CONTRACT = {
    "project": "registered Git project",
    "enabled": "true for read-only Trail review; false to revoke",
}


def dispatch(home, store, action, p):
    key = ident(p["project"])
    with store.transaction("entire-review"):
        store.put(
            "entire_review_permissions",
            key,
            {"enabled": p["enabled"], "scope": "single_project_trail_and_findings"},
        )
    return {"project": key, "enabled": p["enabled"]}


ACTION = ActionDef(
    name="authorize_entire_review",
    effect_class="publish-credentials",
    never_auto=None,
    contract=CONTRACT,
    preflight=None,
    dispatch=dispatch,
)
