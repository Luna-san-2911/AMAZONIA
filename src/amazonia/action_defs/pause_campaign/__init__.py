"""pause_campaign: Pause a campaign on a Remote."""

from __future__ import annotations

from ...action_defs.definition import ActionDef
from ...action_defs.shared_dispatch import campaign_directive
from ...action_defs.shared_preflight import host_known


CONTRACT = {"host": "id", "id": "campaign"}


ACTION = ActionDef(
    name="pause_campaign",
    effect_class="pause",
    never_auto=None,
    contract=CONTRACT,
    preflight=host_known,
    dispatch=campaign_directive,
)
