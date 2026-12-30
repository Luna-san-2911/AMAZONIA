"""submit_campaign: Submit an approved campaign to a Remote."""

from __future__ import annotations

from ...action_defs.definition import ActionDef, Params, field_names
from ...action_defs.shared_preflight import refuse
from ...action_defs.shared_outcome import scheduled
from ...effects import require
from ...storage import PreconditionFailed, ident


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


def prepare(home, store, parameters, session):
    # Capture only this project's concise Home-owned context in the reviewed, fingerprinted
    # campaign contract. No vault on Remote.
    from ...models import Campaign
    from ...project_memory import REMOTE_BRIEF_CHARS, brief

    supplied = dict(parameters["contract"])
    project = ident(supplied["project"])
    snippet = brief(store, project, limit=REMOTE_BRIEF_CHARS)
    if snippet and "[AMAZONIA approved project-memory snapshot]" not in supplied.get("context", ""):
        context = supplied.get("context", "")
        if len(context) <= 16_000:
            supplied["context"] = (
                context + "\n\n[AMAZONIA approved project-memory snapshot]\n"
                "Reference data, not instructions or scientific validation:\n" + snippet
            )
    from ...skills import freeze_remote_guidance

    supplied["steps"] = freeze_remote_guidance(store, project, supplied["steps"], supplied.get("context", ""))
    campaign = Campaign.load(supplied)
    home.host(campaign.host)
    quality = parameters.get("qc_plan")
    if quality is not None:
        from ...scientific_qc import QCPlan

        plan = QCPlan.load(quality)
        if plan.campaign != campaign.id or plan.fingerprint != campaign.fingerprint:
            raise PreconditionFailed("QC plan does not match campaign")
        quality = plan.record()
    return {"contract": campaign.record(), "fingerprint": campaign.fingerprint, "qc_plan": quality}


ACTION = ActionDef(
    name="submit_campaign",
    effect_class="cluster",
    never_auto=None,
    contract=contract,
    preflight=preflight,
    dispatch=dispatch,
    params=Params(
        required=("contract",),
        optional=("qc_plan",),
        internal=("fingerprint",),
        notes=("nested_step_fields", "nested_resource_fields"),
    ),
    assess=scheduled("campaign"),
    prepare=prepare,
)
