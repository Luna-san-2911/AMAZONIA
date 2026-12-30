"""submit_scientific_qc: Submit a scientific QC plan to a Remote."""

from __future__ import annotations

from ...action_defs.definition import ActionDef, Params, ANY_TURN, Memory
from ...action_defs.shared_memory import delegation_scope
from ...storage import PreconditionFailed, ident
from ...action_defs.shared_preflight import host_known
from ...action_defs.shared_outcome import scheduled


CONTRACT = {"host": "registered host", "id": "campaign", "plan": "validated scientific QC plan"}


def summary(p, record):
    rows = []
    plan = p["plan"]
    rows += [f"Scientific campaign: {plan['campaign']}",
             f"Approved evaluator: {plan['validator']}",
             f"Evaluator SHA256: {plan['validator_sha256']}",
             f"Resource allocation: {plan['resources']}"]
    for row in plan["criteria"]:
        rows.append(f"    Scientific threshold: {row['metric']} {row['operator']} {row['threshold']}")
    rows.append("Scientific acceptance still requires a separate researcher approval.")
    return rows


def dispatch(home, store, action, p):
    remote = home.remote_factory(home.host(p["host"]))
    return remote.request("submit_qc", plan=p["plan"])


def prepare(home, store, parameters, session):
    from ...scientific_qc import QCPlan

    plan = QCPlan.load(parameters["plan"])
    if plan.campaign != parameters["id"]:
        raise PreconditionFailed("Scientific QC plan and campaign identifier disagree")
    home.host(parameters["host"])
    return parameters


ACTION = ActionDef(
    name="submit_scientific_qc",
    effect_class="cluster",
    never_auto=None,
    requested_by=ANY_TURN,
    contract=CONTRACT,
    preflight=host_known,
    dispatch=dispatch,
    summary=summary,
    params=Params(required=("host", "id", "plan")),
    assess=scheduled("campaign"),
    prepare=prepare,
    memory=Memory(scope=delegation_scope),
)
