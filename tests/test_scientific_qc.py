"""Independent compute-node scientific validation, not a text-only approval."""
from pathlib import Path
import json
import pytest
from conftest import remote_path

from amazonia.campaign import Runner, approve
from amazonia.models import Resources
from amazonia.remote import dispatch
from amazonia.scientific_qc import QCPlan, Criterion, plan_qc, run_qc
from amazonia.storage import Blocked, checksum


def prepare(runtime, campaign_factory, *, value=3):
    store, scheduler, config, root = runtime
    campaign = campaign_factory("scientific-assembly")
    approve(store, campaign, config["roots"])
    runner = Runner(store, campaign, config, scheduler)
    runner.tick()
    jid = runner.state["steps"]["prepare"]["attempts"][0]["job_id"]
    scheduler.finish(jid, text="independent source for QC")
    assert runner.tick() == "technical_complete"
    source = root / "independent_validator.py"
    source.write_text(
        "import json, sys\n"
        "manifest=json.load(open(sys.argv[1]))\n"
        "rec={'artifacts':{k:v['sha256'] for k,v in manifest['artifacts'].items()},"
        f"'metrics':{{'bridge_support':{value}}}}}\n"
        "json.dump(rec,open(sys.argv[2],'w'))\n"
    )
    plan = QCPlan(campaign=campaign.id, fingerprint=campaign.fingerprint,
                  validator=remote_path(source), validator_sha256=checksum(source),
                  resources=Resources("cpu", 1, 100, 5),
                  criteria=[Criterion("bridge_support", "min", 3)])
    return campaign, plan, runner


def test_full_qc_and_explicit_scientific_acceptance(runtime, campaign_factory, monkeypatch):
    store, scheduler, config, root = runtime
    campaign, plan, runner = prepare(runtime, campaign_factory)
    req = dispatch(store, {"protocol": 1, "operation": "submit_qc",
                           "payload": {"plan": plan.record()}}, scheduler=scheduler)
    assert req["job_id"]
    monkeypatch.setenv("SLURM_JOB_ID", req["job_id"])
    monkeypatch.setenv("SLURM_JOB_NAME", store.get("qc_jobs", campaign.id)["name"])
    monkeypatch.chdir(store.root / "qc_workers" / campaign.id)
    receipt = run_qc(store, config, campaign.id)
    assert receipt["passed"]
    scheduler.finish(req["job_id"])
    result = dispatch(store, {"protocol": 1, "operation": "accept", "payload": {
        "id": campaign.id, "fingerprint": campaign.fingerprint,
        "evidence": "Independent validator checked all artifacts and support metric"}}, scheduler=scheduler)
    assert result["qc_receipt_sha256"]
    assert len(result["artifacts"]) == 1
    assert plan_qc(store, config, plan.record(), scheduler=scheduler)["existing"]


def test_failed_qc_blocks_textual_acceptance(runtime, campaign_factory, monkeypatch):
    store, scheduler, config, root = runtime
    campaign, plan, runner = prepare(runtime, campaign_factory, value=2)
    req = plan_qc(store, config, plan.record(), scheduler=scheduler)
    monkeypatch.setenv("SLURM_JOB_ID", req["job_id"])
    monkeypatch.setenv("SLURM_JOB_NAME", store.get("qc_jobs", campaign.id)["name"])
    monkeypatch.chdir(store.root / "qc_workers" / campaign.id)
    receipt = run_qc(store, config, campaign.id)
    assert not receipt["passed"]
    assert not receipt["metrics"]["bridge_support"]["passed"]
    scheduler.finish(req["job_id"])
    with pytest.raises(Blocked, match="independent scientific QC"):
        dispatch(store, {"protocol": 1, "operation": "accept", "payload": {
            "id": campaign.id, "fingerprint": campaign.fingerprint,
            "evidence": "Looks okay"}}, scheduler=scheduler)


def test_validator_change_prevents_running_scientific_qc(runtime, campaign_factory, monkeypatch):
    store, scheduler, config, root = runtime
    campaign, plan, runner = prepare(runtime, campaign_factory)
    req = plan_qc(store, config, plan.record(), scheduler=scheduler)
    monkeypatch.setenv("SLURM_JOB_ID", req["job_id"])
    monkeypatch.setenv("SLURM_JOB_NAME", store.get("qc_jobs", campaign.id)["name"])
    monkeypatch.chdir(store.root / "qc_workers" / campaign.id)
    (root / "independent_validator.py").write_text("print('tampered')\n")
    with pytest.raises(Blocked, match="evaluator changed"):
        run_qc(store, config, campaign.id)


def test_qc_cannot_use_self_modified_validator_or_outside_artifacts(runtime, campaign_factory):
    store, scheduler, config, root = runtime
    campaign, plan, runner = prepare(runtime, campaign_factory)
    bad = {**plan.record(), "validator": remote_path(root / campaign.id / "danger.py")}
    with pytest.raises(Blocked):
        plan_qc(store, config, bad, scheduler=scheduler)
    with pytest.raises(ValueError):
        QCPlan.load({**plan.record(), "criteria": []})
    with pytest.raises(ValueError):
        QCPlan.load({**plan.record(), "criteria": [
            {"metric": "support", "operator": "python_eval", "threshold": 1}]})


def test_qc_respects_campaign_budget(runtime, campaign_factory):
    store, scheduler, config, root = runtime
    campaign, plan, runner = prepare(runtime, campaign_factory)
    tiny = {**plan.record(), "resources": Resources("cpu", 1, 100, 120).__dict__}
    expensive = QCPlan.load(tiny)
    # 10 minutes of step + controller resources are already charged.
    state = store.get("controllers", campaign.id, {"attempts": []})
    store.put("controllers", campaign.id, {"attempts": [
        {"resources": {"cpus": 1, "minutes": 1900, "gpus": 0}}]})
    with pytest.raises(Blocked, match="Insufficient campaign budget"):
        plan_qc(store, config, expensive.record(), scheduler=scheduler)



def test_tampered_qc_metric_fails_closed_even_if_passed_flag_is_true(runtime, campaign_factory, monkeypatch):
    store, scheduler, config, root = runtime
    campaign, plan, runner = prepare(runtime, campaign_factory)
    req = plan_qc(store, config, plan.record(), scheduler=scheduler)
    monkeypatch.setenv("SLURM_JOB_ID", req["job_id"])
    monkeypatch.setenv("SLURM_JOB_NAME", store.get("qc_jobs", campaign.id)["name"])
    monkeypatch.chdir(store.root / "qc_workers" / campaign.id)
    original = run_qc(store, config, campaign.id)
    scheduler.finish(req["job_id"])
    tampered = dict(original)
    tampered["metrics"] = {"bridge_support": {"value": 0, "operator": "min",
                                               "threshold": 3, "passed": True}}
    store.put("qc_receipts", campaign.id, tampered)
    with pytest.raises(Blocked, match="does not meet"):
        dispatch(store, {"protocol": 1, "operation": "accept", "payload": {
            "id": campaign.id, "fingerprint": campaign.fingerprint,
            "evidence": "This evidence has not actually passed"}}, scheduler=scheduler)


def test_acceptance_does_not_read_large_artifacts_on_login(runtime, campaign_factory, monkeypatch):
    import amazonia.storage as storage
    store, scheduler, config, root = runtime
    campaign, plan, runner = prepare(runtime, campaign_factory)
    req = plan_qc(store, config, plan.record(), scheduler=scheduler)
    monkeypatch.setenv("SLURM_JOB_ID", req["job_id"])
    monkeypatch.setenv("SLURM_JOB_NAME", store.get("qc_jobs", campaign.id)["name"])
    monkeypatch.chdir(store.root / "qc_workers" / campaign.id)
    run_qc(store, config, campaign.id)
    scheduler.finish(req["job_id"])
    with monkeypatch.context() as patch:
        patch.setattr(storage, "checksum", lambda *a, **k: (_ for _ in ()).throw(
            AssertionError("No large-file hashing allowed on login-node RPC")))
        result = dispatch(store, {"protocol": 1, "operation": "accept", "payload": {
            "id": campaign.id, "fingerprint": campaign.fingerprint,
            "evidence": "QC metrics and artifacts independently reviewed"}}, scheduler=scheduler)
    assert result["qc_receipt_sha256"]



def test_passing_qc_receipt_cannot_be_accepted_before_slurm_success(runtime, campaign_factory, monkeypatch):
    store, scheduler, config, root = runtime
    campaign, plan, runner = prepare(runtime, campaign_factory)
    req = plan_qc(store, config, plan.record(), scheduler=scheduler)
    monkeypatch.setenv("SLURM_JOB_ID", req["job_id"])
    monkeypatch.setenv("SLURM_JOB_NAME", store.get("qc_jobs", campaign.id)["name"])
    monkeypatch.chdir(store.root / "qc_workers" / campaign.id)
    assert run_qc(store, config, campaign.id)["passed"]
    with pytest.raises(Blocked, match="scheduler job must be confirmed"):
        dispatch(store, {"protocol": 1, "operation": "accept", "payload": {
            "id": campaign.id, "fingerprint": campaign.fingerprint,
            "evidence": "Reviewed"}}, scheduler=scheduler)
    scheduler.finish(req["job_id"], status="TIMEOUT", code="0:15")
    with pytest.raises(Blocked, match="scheduler job must be confirmed"):
        dispatch(store, {"protocol": 1, "operation": "accept", "payload": {
            "id": campaign.id, "fingerprint": campaign.fingerprint,
            "evidence": "Reviewed"}}, scheduler=scheduler)
