"""Preflight is a real budgeted job and fail-closed scheduler gate."""
from dataclasses import replace
import json
from pathlib import Path

import pytest

from amazonia.campaign import Runner, approve
from amazonia.models import Campaign, Resources
from amazonia.preflight import tests_digest as preflight_digest, runtime_key, run_step_preflight
from amazonia.storage import Blocked
from amazonia.capacity import active_count


def build(campaign_factory, *, name="guarded", budget=2500):
    base = campaign_factory(name, cpu_budget=budget)
    step = replace(base.steps[0],
                   preflight_tests=[["python3", "--version"]],
                   preflight_resources=Resources("cpu", 1, 100, 2))
    return replace(base, steps=[step])


def passed_receipt(c, runner, check):
    step = c.steps[0]
    rec = runner.state["steps"][step.id]
    return {"passed": True, "campaign_fingerprint": c.fingerprint,
            "step": step.id, "job_id": check["job_id"],
            "tests_sha256": preflight_digest(step), "runtime": runtime_key(step, rec),
            "checks": [{"argv": ["python3", "--version"], "passed": True, "exit_code": 0}],
            "scientifically_validated": False}


def test_old_campaign_contract_fingerprint_is_unchanged(campaign_factory):
    c = campaign_factory()
    assert "preflight_tests" not in c.record()["steps"][0]
    assert "preflight_resources" not in c.record()["steps"][0]
    assert Campaign.load(c.record()).fingerprint == c.fingerprint


def test_preflight_precedes_production_and_charges_budget(runtime, campaign_factory):
    store, scheduler, config, _ = runtime
    c = build(campaign_factory)
    assert Campaign.load(c.record()).fingerprint == c.fingerprint
    approve(store, c, config["roots"])
    runner = Runner(store, c, config, scheduler)
    assert runner.tick() == "running"
    rec = runner.state["steps"]["prepare"]
    assert rec["status"] == "preflight_active"
    assert len(rec["attempts"]) == 0
    assert active_count(store, scheduler) == 1
    check = rec["preflights"][0]
    assert "_preflight" in (Path(check["work"]) / ".amazonia-preflight.sh").read_text()
    receipt = passed_receipt(c, runner, check)
    (Path(check["work"]) / "preflight-receipt.json").write_text(json.dumps(receipt))
    scheduler.finish(check["job_id"])
    assert runner.tick() == "running"
    assert rec["status"] == "active"
    assert len(rec["attempts"]) == 1
    assert runner.spend()[0] >= 2 + 10
    scheduler.finish(rec["attempts"][0]["job_id"])
    assert runner.tick() == "technical_complete"


def test_missing_receipt_never_launches_production(runtime, campaign_factory):
    store, scheduler, config, _ = runtime
    c = build(campaign_factory, name="missing-receipt")
    approve(store, c, config["roots"])
    runner = Runner(store, c, config, scheduler)
    runner.tick()
    rec = runner.state["steps"]["prepare"]
    scheduler.finish(rec["preflights"][0]["job_id"])
    assert runner.tick() == "failed"
    assert rec["attempts"] == []


def test_wrong_receipt_never_launches_production(runtime, campaign_factory):
    store, scheduler, config, _ = runtime
    c = build(campaign_factory, name="wrong-receipt")
    approve(store, c, config["roots"])
    runner = Runner(store, c, config, scheduler)
    runner.tick()
    rec = runner.state["steps"]["prepare"]
    check = rec["preflights"][0]
    data = passed_receipt(c, runner, check)
    data["tests_sha256"] = "0"*64
    (Path(check["work"]) / "preflight-receipt.json").write_text(json.dumps(data))
    scheduler.finish(check["job_id"])
    assert runner.tick() == "failed"
    assert not rec["attempts"]


def test_insufficient_budget_rejects_before_any_jobs(runtime, campaign_factory):
    store, scheduler, config, _ = runtime
    c = build(campaign_factory, name="low-preflight-budget", budget=1)
    approve(store, c, config["roots"])
    runner = Runner(store, c, config, scheduler)
    assert runner.tick() == "failed"
    assert not scheduler.calls


def test_banned_preflight_executables_and_invalid_requirements(campaign_factory):
    c = campaign_factory()
    with pytest.raises(ValueError):
        replace(c.steps[0], preflight_tests=[["sbatch", "script.sbatch"]],
                preflight_resources=Resources("cpu", 1, 100, 1))
    with pytest.raises(ValueError):
        replace(c.steps[0], preflight_tests=[["python3", "--version"]])
    with pytest.raises(ValueError):
        replace(c.steps[0], preflight_tests=[["python3", "--version"]],
                preflight_resources=Resources("cpu", 2, 100, 1))


def test_unknown_scheduler_blocks_preflight_admission(runtime, campaign_factory):
    from amazonia.slurm import JobStatus
    store, scheduler, config, _ = runtime
    c = build(campaign_factory, name="unknown-preflight")
    approve(store, c, config["roots"])
    runner = Runner(store, c, config, scheduler)
    runner.tick()
    rec = runner.state["steps"]["prepare"]
    jid = rec["preflights"][0]["job_id"]
    scheduler.jobs[jid]["state"] = JobStatus("UNKNOWN", source="fake")
    assert runner.tick() == "running"
    assert runner.tick() == "running"
    with pytest.raises(Blocked, match="accounting unresolved"):
        runner.tick()
    assert not rec["attempts"]



def test_actual_compute_worker_emits_bound_receipt(runtime, campaign_factory, monkeypatch):
    from amazonia.process import Result
    import amazonia.preflight as preflight_module
    store, scheduler, config, _ = runtime
    c = build(campaign_factory, name="worker-check")
    approve(store, c, config["roots"])
    runner = Runner(store, c, config, scheduler)
    runner.tick()
    check = runner.state["steps"]["prepare"]["preflights"][0]
    monkeypatch.chdir(check["work"])
    monkeypatch.setenv("SLURM_JOB_ID", check["job_id"])
    monkeypatch.setenv("SLURM_JOB_NAME", check["name"])
    monkeypatch.setattr(preflight_module, "run",
                        lambda argv, **kwargs: Result(0, "Python 3.11", ""))
    receipt = run_step_preflight(store, c.id, "prepare")
    assert receipt["passed"] is True
    assert receipt["checks"][0]["exit_code"] == 0
    assert json.loads((Path(check["work"]) / "preflight-receipt.json").read_text()) == receipt
    scheduler.finish(check["job_id"])
    runner.tick()
    assert len(runner.state["steps"]["prepare"]["attempts"]) == 1


def test_preflight_recovers_approved_missing_module_before_production(runtime, campaign_factory):
    from amazonia.dependency_recovery import normalize_rules
    from amazonia.models import Step
    store, scheduler, config, _ = runtime
    base = build(campaign_factory, name="recover-before-production")
    rule = {"missing": ["samtools"], "modules": ["samtools/1.21"],
            "tests": [["samtools", "--version"]]}
    step = replace(base.steps[0], max_attempts=2, software_recovery=[rule])
    c = replace(base, steps=[step])
    approve(store, c, config["roots"])
    runner = Runner(store, c, config, scheduler)
    runner.tick()
    rec = runner.state["steps"]["prepare"]
    first = rec["preflights"][0]
    (Path(first["work"]) / ".amazonia-preflight.log").write_text("samtools: command not found\n")
    scheduler.finish(first["job_id"], "FAILED", "127:0")
    assert runner.tick() == "running"
    assert len(rec["preflights"]) == 2
    assert not rec["attempts"]
    second = rec["preflights"][1]
    assert second["runtime"]["recovery"] == 0
    (Path(second["work"]) / "preflight-receipt.json").write_text(
        json.dumps(passed_receipt(c, runner, second)))
    scheduler.finish(second["job_id"])
    runner.tick()
    assert len(rec["attempts"]) == 1
    assert "_recover_dependency" in (Path(rec["attempts"][0]["work"]) / ".amazonia-job.sh").read_text()
