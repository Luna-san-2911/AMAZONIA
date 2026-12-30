"""pause_project: Pause an authorized research project on a Remote."""

from __future__ import annotations

from ...action_defs.definition import ActionDef
from ...action_defs.shared_dispatch import project_directive
from ...action_defs.shared_preflight import host_known


CONTRACT = {"host": "registered Remote ID", "project": "authorized research project ID"}


ACTION = ActionDef(
    name="pause_project",
    effect_class="pause",
    never_auto=None,
    contract=CONTRACT,
    preflight=host_known,
    dispatch=project_directive,
)
