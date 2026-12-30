"""resume_project: Resume a paused research project on a Remote."""

from __future__ import annotations

from ...action_defs.definition import ActionDef
from ...action_defs.shared_dispatch import project_directive
from ...action_defs.shared_preflight import host_known


CONTRACT = {"host": "registered Remote ID", "project": "same unchanged approved grant"}


ACTION = ActionDef(
    name="resume_project",
    effect_class="cluster",
    never_auto=None,
    contract=CONTRACT,
    preflight=host_known,
    dispatch=project_directive,
)
