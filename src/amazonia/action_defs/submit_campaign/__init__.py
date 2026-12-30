"""submit_campaign: Submit an approved campaign to a Remote."""

from __future__ import annotations

from ...action_defs.definition import ActionDef, field_names
from ...action_defs.shared_preflight import refuse
from ...effects import require
from ...storage import PreconditionFailed


def contract() -> dict:
    """Field names come from the dataclasses, so they cannot drift from what the handler builds."""
    from ...models import Campaign, Resources, Step

    return {
        "contract": field_names(Campaign),
        "nested_step_fields": field_names(Step),
        "nested_resource_fields": field_names(Resources),
    }


def preflight(home, store, p):
    from ...models import Campaign

    campaign = require(Campaign.load, p["contract"])
    if campaign.fingerprint != p["fingerprint"]:
        raise PreconditionFailed("Approval does not match exact campaign")
    require(home.host, campaign.host)
    quality = p.get("qc_plan")
    if quality is not None:
        from ...scientific_qc import QCPlan

        plan = require(QCPlan.load, quality)
        if plan.campaign != campaign.id or plan.fingerprint != campaign.fingerprint:
            raise PreconditionFailed("QC requirements differ from the approved campaign")
    from ...home import campaign_conflict

    refuse(campaign_conflict(store, campaign, quality))


def dispatch(home, store, action, p):
    from ...models import Campaign

    return home.submit(
        Campaign.load(p["contract"]), approved_fingerprint=p["fingerprint"], qc_plan=p.get("qc_plan")
    )


ACTION = ActionDef(
    name="submit_campaign",
    effect_class="cluster",
    never_auto=None,
    contract=contract,
    preflight=preflight,
    dispatch=dispatch,
)
