"""authorize_entire_capture: Allow or revoke local-only Egin session capture for a project."""

from __future__ import annotations

from ...action_defs.definition import ActionDef
from ...storage import ident


CONTRACT = {
    "project": "registered Git project ID",
    "enabled": "explicit boolean for local-only Egin session capture",
}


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


ACTION = ActionDef(
    name="authorize_entire_capture",
    effect_class="publish-credentials",
    never_auto=None,
    contract=CONTRACT,
    preflight=None,
    dispatch=dispatch,
)
