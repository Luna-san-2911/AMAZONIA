"""accept_campaign: Accept a finished campaign on a Remote after review."""

from __future__ import annotations

from ...action_defs.definition import ActionDef
from ...action_defs.shared_dispatch import campaign_directive
from ...action_defs.shared_preflight import host_known


CONTRACT = {
    "host": "id",
    "id": "campaign",
    "fingerprint": "exact",
    "evidence": "reviewer/user evidence and limitations",
}


ACTION = ActionDef(
    name="accept_campaign",
    effect_class="cluster",
    never_auto=None,
    contract=CONTRACT,
    preflight=host_known,
    dispatch=campaign_directive,
)
