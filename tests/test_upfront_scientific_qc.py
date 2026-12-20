"""Single upfront campaign authorization binds scientific QC and its budget."""
from dataclasses import replace
import pytest
from conftest import remote_path

from amazonia.campaign import Runner
from amazonia.models import Resources
from amazonia.remote import dispatch
from amazonia.scientific_qc import QCPlan, Criterion
from amazonia.storage import Blocked, checksum


def prepared_plan(campaign, root):
    validator = root / "validation.py"
    validator.write_text("import sys\nprint('independent review')\n")
    return QCPlan(campaign=campaign.id, fingerprint=campaign.fingerprint,
                  validator=remote_path(validator), validator_sha256=checksum(validator),
                  resources=Resources("cpu", 1, 100, 5),
                  criteria=[Criterion("bridge_support", "min", 3)])


def test_one_time_approval_records_qc_before_any_scientific_steps(runtime, campaign_factory):
    store, scheduler, config, root = runtime
    campaign = campaign_factory("campaign-with-qc")
    plan = prepared_plan(campaign, root)
    response = dispatch(store, {"protocol": 1, "operation": "submit",
                                "payload": {"contract": campaign.record(),
                                            "fingerprint": campaign.fingerprint,
                                            "qc_plan": plan.record()}}, scheduler=scheduler)
    assert response["job_id"]
    assert store.get("qc_plans", campaign.id) == plan.record()
    assert len(scheduler.calls) == 2  # controller and approved successor
    runner = Runner(store, campaign, config, scheduler)
    runner.tick()
    assert len(scheduler.calls) == 3  # first scientific step
    assert runner.qc_reserved() == (5, 0)


def test_reserved_qc_capacity_prevents_budget_starvation(runtime, campaign_factory):
    store, scheduler, config, root = runtime
    campaign = campaign_factory("too-small-for-science", cpu_budget=20)
    plan = prepared_plan(campaign, root)
    response = dispatch(store, {"protocol": 1, "operation": "submit",
                                "payload": {"contract": campaign.record(),
                                            "fingerprint": campaign.fingerprint,
                                            "qc_plan": plan.record()}}, scheduler=scheduler)
    assert response["successor"] is None
    runner = Runner(store, campaign, config, scheduler)
    assert runner.tick() == "failed"
    assert not any(s["status"] == "active" for s in runner.state["steps"].values())


def test_submitted_qc_contract_is_immutable(runtime, campaign_factory):
    store, scheduler, config, root = runtime
    campaign = campaign_factory("no-qc-change")
    plan = prepared_plan(campaign, root)
    dispatch(store, {"protocol": 1, "operation": "submit",
                     "payload": {"contract": campaign.record(),
                                 "fingerprint": campaign.fingerprint,
                                 "qc_plan": plan.record()}}, scheduler=scheduler)
    changed = {**plan.record(), "criteria": [
        {"metric": "bridge_support", "operator": "min", "threshold": 1}]}
    with pytest.raises(Blocked, match="scientific QC contract"):
        dispatch(store, {"protocol": 1, "operation": "submit",
                         "payload": {"contract": campaign.record(),
                                     "fingerprint": campaign.fingerprint,
                                     "qc_plan": changed}}, scheduler=scheduler)



def test_qc_allocation_is_charged_exactly_once_after_submission(runtime, campaign_factory):
    from amazonia.campaign import approve
    from amazonia.scientific_qc import plan_qc
    store, scheduler, config, root = runtime
    c = campaign_factory("qc-spend")
    plan = prepared_plan(c, root)
    approve(store, c, config["roots"])
    from amazonia.scientific_qc import register_qc_contract
    register_qc_contract(store, config, plan.record())
    runner = Runner(store, c, config, scheduler)
    assert runner.qc_reserved() == (5, 0)
    assert runner.spend() == (0, 0)
    store.put("states", c.id, {"id": c.id, "fingerprint": c.fingerprint,
                               "status": "technical_complete", "artifacts": [
        {"id": "sample", "step": "prepare", "path": str(root / "artifact.fa"),
         "sha256": "a"*64}], "steps": {}, "updated_at": 0})
    plan_qc(store, config, plan.record(), scheduler=scheduler)
    runner = Runner(store, c, config, scheduler)
    assert runner.qc_reserved() == (0, 0)
    assert runner.spend() == (5, 0)
