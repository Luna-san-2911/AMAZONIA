"""submit_campaign: Submit an approved campaign to a Remote."""

from __future__ import annotations

from ...action_defs.definition import ActionDef, Params, field_names, ANY_TURN, Memory
from ...action_defs.shared_memory import contract_scope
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


def summary(p, record):
    rows = []
    rows.extend(_campaign_review(p))
    return rows


def _campaign_review(p):
    import json
    rows = []
    c = p["contract"]
    rows += [f"Research objective: {c['objective']}",
             f"Project / host: {c['project']} / {c['host']}",
             f"Output workspace: {c['workspace']}",
             f"Steps: {len(c['steps'])}; maximum parallel: {c['max_parallel']}",
             f"Approved total CPU minutes: {c['max_cpu_minutes']}",
             f"Approved total GPU minutes: {c['max_gpu_minutes']}",
             f"Inputs: {', '.join(c['input_artifacts']) or 'none registered'}",
             f"Campaign dependencies: {', '.join(c['depends_on']) or 'none'}"]
    for s in c["steps"]:
        res = s["resources"]
        rows.append(f"  • {s['id']} ({s['kind']}): {res['cpus']} CPUs / "
                    f"{res['memory_mb']} MB / {res['minutes']} min; "
                    f"max attempts {s['max_attempts']}")
        if s["kind"] == "code":
            rows.append(f"    Coding goal: {s['agent_objective'][:250]}")
        else:
            rows.append("    Approved command: "
                        + " ".join(s["argv"])[:250])
        if s["max_memory_mb"] or s["max_minutes"]:
            rows.append("    Recovery ceilings: "
                        + str(s["max_memory_mb"] or res["memory_mb"]) + " MB, "
                        + str(s["max_minutes"] or res["minutes"]) + " min")
        if s.get("preflight_tests"):
            pre = s["preflight_resources"]
            rows.append("    Compute preflight: {} CPUs / {} MB / {} min".format(
                pre["cpus"], pre["memory_mb"], pre["minutes"]))
            for test in s["preflight_tests"]:
                rows.append("    Approved preflight argv: " + json.dumps(test))
        if s.get("software_environment"):
            rows.append("    Validated software environment: " + s["software_environment"])
        for rule in s.get("software_recovery", []):
            rows.append("    Approved dependency recovery: " + json.dumps(rule, sort_keys=True))
        rows.append(f"    Declared outputs: {', '.join(s['outputs']) or 'none'}")
    if p.get("qc_plan"):
        quality = p["qc_plan"]
        rows.append(f"Independent QC evaluator: {quality['validator']}")
        rows.append(f"QC fingerprint: {quality['validator_sha256']}")
        for item in quality["criteria"]:
            rows.append(f"    Required QC: {item['metric']} {item['operator']} {item['threshold']}")
        rows.append("Scientific acceptance requires a separate reviewer signoff.")
    else:
        rows.append("Independent scientific QC must be approved separately before acceptance.")
    rows.append(f"Exact campaign fingerprint: {p['fingerprint']}")
    return rows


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
    requested_by=ANY_TURN,
    contract=contract,
    preflight=preflight,
    dispatch=dispatch,
    summary=summary,
    params=Params(
        required=("contract",),
        optional=("qc_plan",),
        internal=("fingerprint",),
        notes=("nested_step_fields", "nested_resource_fields"),
    ),
    assess=scheduled("campaign"),
    prepare=prepare,
    memory=Memory(scope=contract_scope, event=("campaign", "submitted"), failure_kind="campaign"),
)
