"""End-to-end simulated remote Code-agent campaign step."""
from dataclasses import replace
from pathlib import Path
import json
import pytest
from amazonia.campaign import Runner, approve
from amazonia.models import Resources, Step, Campaign
from amazonia.remote import run_agent_step
from amazonia.storage import Blocked


def code_campaign(build):
    c = build("code-agent")
    s = replace(c.steps[0], argv=[], kind="code",
                agent_project="example", agent_objective="Review data and produce a report",
                agent_skills=["scientific-research"], outputs=["result.json"])
    return replace(c, steps=[s])


def test_code_agent_contract_requires_receipt(campaign_factory):
    c = campaign_factory()
    with pytest.raises(ValueError):
        replace(c.steps[0], argv=[], kind="code", agent_project="example",
                agent_objective="Analyze", outputs=["untracked.txt"])
    with pytest.raises(ValueError):
        replace(c.steps[0], argv=[], kind="code", agent_project="example",
                agent_objective="Analyze",
                resources=Resources("cpu", 1, 100, 1), outputs=["result.json"])
    assert Campaign.load(code_campaign(campaign_factory).record()).steps[0].kind == "code"


def test_compute_node_agent_step_uses_approved_worktree(runtime, campaign_factory, monkeypatch):
    import amazonia.project_worker
    store, scheduler, config, root = runtime
    c = code_campaign(campaign_factory)
    approve(store, c, config["roots"])
    runner = Runner(store, c, config, scheduler)
    assert runner.tick() == "running"
    attempt = runner.state["steps"]["prepare"]["attempts"][0]
    jid = attempt["job_id"]
    script = Path(attempt["work"]) / ".amazonia-job.sh"
    assert "_agent_step" in script.read_text()
    work = Path(attempt["work"])
    monkeypatch.chdir(work)
    monkeypatch.setenv("SLURM_JOB_ID", jid)
    monkeypatch.setenv("SLURM_JOB_NAME", attempt["name"])
    calls = []
    def fake_code(store, **kwargs):
        calls.append(kwargs)
        return {"worktree": {"id": "test"}, "summary": "A review", "validated": False}
    monkeypatch.setattr(amazonia.project_worker, "run_worker", fake_code)
    result = run_agent_step(store, c.id, "prepare")
    assert result["status"] == "technical_result"
    output = json.loads((work / "result.json").read_text())
    assert output["scientifically_validated"] is False
    assert calls[0]["project"] == "example"
    assert "scientific-research" in c.steps[0].agent_skills
    scheduler.finish(jid)
    assert runner.tick() == "technical_complete"
    assert runner.state["artifacts"][0]["id"].startswith("a-")


def test_agent_step_refuses_login_node(runtime, campaign_factory, monkeypatch):
    store, scheduler, config, root = runtime
    c = code_campaign(campaign_factory)
    approve(store, c, config["roots"])
    monkeypatch.delenv("SLURM_JOB_ID", raising=False)
    with pytest.raises(Blocked):
        run_agent_step(store, c.id, "prepare")


def test_agent_step_rejects_wrong_scheduler_job(runtime, campaign_factory, monkeypatch):
    store, scheduler, config, root = runtime
    c = code_campaign(campaign_factory)
    approve(store, c, config["roots"])
    runner = Runner(store, c, config, scheduler)
    runner.tick()
    a = runner.state["steps"]["prepare"]["attempts"][0]
    monkeypatch.setenv("SLURM_JOB_ID", "900000")
    monkeypatch.setenv("SLURM_JOB_NAME", a["name"])
    monkeypatch.chdir(a["work"])
    with pytest.raises(Blocked, match="not registered"):
        run_agent_step(store, c.id, "prepare")
