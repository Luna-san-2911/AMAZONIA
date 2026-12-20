from dataclasses import replace
import pytest
from conftest import remote_path
from amazonia.campaign import Runner, approve
from amazonia.remote import dispatch
from amazonia.models import Step
from amazonia.registry import Registry
from amazonia.storage import Blocked


def test_whole_campaign_and_scientific_acceptance(runtime, campaign_factory):
    store, scheduler, config, root = runtime
    a = campaign_factory("upstream")
    approve(store, a, config["roots"])
    runner = Runner(store, a, config, scheduler)
    assert runner.tick() == "running"
    jid = runner.state["steps"]["prepare"]["attempts"][0]["job_id"]
    scheduler.finish(jid)
    assert runner.tick() == "technical_complete"
    artifact = runner.state["artifacts"][0]
    reg = Registry(store, config["roots"])
    with pytest.raises(Blocked):
        reg.artifact(artifact["id"])
    # A text-only acceptance must not bypass independent scientific QC.
    with pytest.raises(Blocked, match="independent scientific QC"):
        dispatch(store, {"protocol": 1, "operation": "accept", "payload": {
            "id": a.id, "fingerprint": a.fingerprint,
            "evidence": "Independent QC: count and reference checked."}},
            scheduler=scheduler)
    from amazonia.scientific_qc import QCPlan, Criterion
    from amazonia.models import Resources
    from amazonia.storage import digest, checksum
    validator = root / "validator.py"
    validator.write_text("print('independent validation')\n")
    plan = QCPlan(campaign=a.id, fingerprint=a.fingerprint,
                  validator=remote_path(validator), validator_sha256=checksum(validator),
                  resources=Resources("cpu", 1, 100, 5),
                  criteria=[Criterion("supported_ends", "min", 3)])
    store.put("qc_plans", a.id, plan.record())
    store.put("qc_jobs", a.id, {"job_id": "991"})
    from amazonia.slurm import JobStatus
    scheduler.jobs["991"] = {"name": "azq-test",
                             "state": JobStatus("COMPLETED", "0:0", "sacct")}
    store.put("qc_receipts", a.id, {
        "fingerprint": a.fingerprint, "plan_sha256": digest(plan.record()),
        "job_id": "991",
        "metrics": {"supported_ends": {
            "value": 4, "operator": "min", "threshold": 3, "passed": True}},
        "passed": True, "artifacts": {artifact["id"]: artifact["sha256"]}})
    result = dispatch(store, {"protocol": 1, "operation": "accept", "payload": {
        "id": a.id, "fingerprint": a.fingerprint,
        "evidence": "Independent QC: count and reference checked."}},
        scheduler=scheduler)
    assert artifact["id"] in result["artifacts"]
    assert reg.artifact(artifact["id"])["sha256"] == artifact["sha256"]
    b = campaign_factory("downstream", depends=[a.id])
    approve(store, b, config["roots"])
    other = Runner(store, b, config, scheduler)
    assert other.tick() == "running"
    assert other.state["steps"]["prepare"]["status"] == "active"


def test_dependency_waits_until_acceptance(runtime, campaign_factory):
    store, scheduler, config, root = runtime
    a = campaign_factory("ancestor")
    b = campaign_factory("child", depends=[a.id])
    approve(store, a, config["roots"])
    approve(store, b, config["roots"])
    child = Runner(store, b, config, scheduler)
    assert child.tick() == "waiting_dependency"
    assert not child.state["steps"]
    upstream = Runner(store, a, config, scheduler)
    upstream.tick()
    scheduler.finish(upstream.state["steps"]["prepare"]["attempts"][0]["job_id"])
    upstream.tick()
    assert child.tick() == "waiting_dependency"


def test_oom_retry_is_bounded(runtime, campaign_factory):
    store, scheduler, config, root = runtime
    c = campaign_factory("retry", max_attempts=2, memory_cap=200)
    approve(store, c, config["roots"])
    runner = Runner(store, c, config, scheduler)
    runner.tick()
    rec = runner.state["steps"]["prepare"]
    scheduler.finish(rec["attempts"][0]["job_id"], "OUT_OF_MEMORY", "0:125")
    runner.tick()
    assert len(rec["attempts"]) == 2
    assert rec["attempts"][1]["resources"]["memory_mb"] == 200
    scheduler.finish(rec["attempts"][1]["job_id"], "OUT_OF_MEMORY", "0:125")
    assert runner.tick() == "failed"
    assert len(rec["attempts"]) == 2


def test_budget_does_not_submit(runtime, campaign_factory):
    store, scheduler, config, root = runtime
    c = campaign_factory("lowbudget", cpu_budget=5)
    approve(store, c, config["roots"])
    runner = Runner(store, c, config, scheduler)
    runner.tick()
    assert not scheduler.calls
    assert runner.state["steps"]["prepare"]["status"] == "failed"


def test_campaign_dependency_cycle(runtime, campaign_factory):
    store, scheduler, config, root = runtime
    a = campaign_factory("a", depends=["b"])
    b = campaign_factory("b", depends=["a"])
    approve(store, a, config["roots"])
    with pytest.raises(Blocked):
        approve(store, b, config["roots"])


def test_output_symlink_rejected(runtime, campaign_factory, monkeypatch):
    store, scheduler, config, root = runtime
    c = campaign_factory("symlink-output")
    approve(store, c, config["roots"])
    runner = Runner(store, c, config, scheduler)
    runner.tick()
    jid = runner.state["steps"]["prepare"]["attempts"][0]["job_id"]
    scheduler.finish(jid)
    dest = scheduler.jobs[jid]["cwd"] / "result.txt"
    dest.unlink()
    from pathlib import Path
    try:
        dest.symlink_to("/etc/hosts")
    except OSError as exc:
        if getattr(exc, "winerror", None) != 1314:
            raise
        is_symlink = Path.is_symlink
        monkeypatch.setattr(Path, "is_symlink", lambda path: path == dest or is_symlink(path))
    assert runner.tick() == "failed"
    assert not store.items("artifacts")



def test_campaign_status_distinguishes_technical_and_scientific_completion(runtime, campaign_factory):
    from amazonia.remote import summary
    store, scheduler, config, root = runtime
    c = campaign_factory("science-status")
    approve(store, c, config["roots"])
    runner = Runner(store, c, config, scheduler)
    runner.tick()
    scheduler.finish(runner.state["steps"]["prepare"]["attempts"][0]["job_id"])
    runner.tick()
    status = summary(store, scheduler=scheduler)["campaigns"][0]
    assert status["status"] == "technical_complete"
    assert status["scientific_status"] == "qc_not_completed"
    store.put("qc_receipts", c.id, {"passed": True})
    status = summary(store, scheduler=scheduler)["campaigns"][0]
    assert status["scientific_status"] == "qc_receipt_unconfirmed"
    from amazonia.slurm import JobStatus
    store.put("qc_jobs", c.id, {"job_id": "992"})
    scheduler.jobs["992"] = {"name": "azq-test",
                             "state": JobStatus("COMPLETED", "0:0", "sacct")}
    status = summary(store, scheduler=scheduler)["campaigns"][0]
    assert status["scientific_status"] == "qc_passed_awaiting_review"



def test_failed_independent_qc_is_not_misreported_as_still_running(runtime, campaign_factory):
    from amazonia.remote import summary
    from amazonia.slurm import JobStatus
    store, scheduler, config, root = runtime
    c = campaign_factory("qc-error")
    approve(store, c, config["roots"])
    runner = Runner(store, c, config, scheduler)
    runner.tick()
    scheduler.finish(runner.state["steps"]["prepare"]["attempts"][0]["job_id"])
    runner.tick()
    store.put("qc_jobs", c.id, {"job_id": "2000"})
    scheduler.jobs["2000"] = {"state": JobStatus("FAILED", "2:0", "sacct")}
    assert summary(store, scheduler=scheduler)["campaigns"][0]["scientific_status"] == "qc_job_failed"
    scheduler.jobs["2000"]["state"] = JobStatus("COMPLETED", "0:0", "sacct")
    assert summary(store, scheduler=scheduler)["campaigns"][0]["scientific_status"] == "qc_missing_receipt_after_success"
    scheduler.jobs["2000"]["state"] = JobStatus("UNKNOWN", source="sacct")
    assert summary(store, scheduler=scheduler)["campaigns"][0]["scientific_status"] == "qc_job_accounting_unresolved"
