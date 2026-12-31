"""Live coding guidance, session receipts and native usage counters."""
from pathlib import Path

import pytest

from amazonia.actions import Actions
from amazonia.core_tools import create_tools
from amazonia.home import Home
from amazonia.storage import Blocked, Store


def test_coding_approval_freezes_guidance_and_keeps_tool_count(tmp_path, monkeypatch):
    home = Home(tmp_path / "state", tmp_path / "vault")
    home.store.put("projects", "coffee", {"id": "coffee", "path": str(tmp_path), "head": "0" * 40})
    monkeypatch.setattr("amazonia.project_worker.verified_binary", lambda *_: (tmp_path / "egin", "a" * 64))
    actions = Actions(home)
    pending = actions.propose("code_task", {"project": "coffee", "task_id": "fix",
                             "objective": "Portable path handling", "model": "ollama-local:test",
                             "skills": ["hpc"]}, "session")
    frozen = pending["parameters"]["guidance_snapshot"]
    assert "github-development" not in frozen
    assert "use one amazonia identity" in frozen.lower()
    from amazonia import skills
    read_reference = skills.skill_reference

    def revised_reference(name, reference):
        text = read_reference(name, reference)
        return text + "\nNew coding guidance." if reference == "references/coding.md" else text

    monkeypatch.setattr(skills, "skill_reference", revised_reference)
    seen = {}

    def worker(store, **kwargs):
        seen.update(kwargs)
        return {"scientifically_validated": False}

    monkeypatch.setattr("amazonia.project_worker.run_worker", worker)
    actions.execute(pending["id"], "session", pending["fingerprint"])
    assert frozen in seen["objective"] and "New coding guidance." not in seen["objective"]
    assert "guidance_snapshot" not in seen
    tools = {fn.__name__: fn for fn in create_tools(home, actions, "session")}
    assert len(tools) == 8
    reference = tools["skill_library"]("reference", "github-development", "references/coding.md")
    assert reference and "existing\ntests and interfaces" in reference


def test_remote_code_steps_freeze_separate_guidance_without_changing_legacy_contracts(
        tmp_path, campaign_factory):
    from dataclasses import replace
    from amazonia.models import Campaign
    from amazonia.remote import Host

    home = Home(tmp_path / "home", tmp_path / "vault")
    actions = Actions(home)
    base = campaign_factory(workspace="/authorized/path/sample")
    host = Host(base.host, base.host, "/authorized/path", "a" * 40)
    home.store.put("hosts", base.host, {"host": vars(host)})
    original = base.record()
    assert "agent_guidance" not in original["steps"][0]
    assert Campaign.load(original).fingerprint == base.fingerprint
    code = replace(base.steps[0], kind="code", argv=[], outputs=["result.json"],
                   agent_project="repo", agent_objective="Portable path handling",
                   agent_model="ollama-local:test", agent_skills=["hpc"])
    second = replace(code, id="second", agent_objective="Plotting figure", agent_skills=["visualization"])
    campaign = replace(base, steps=[code, second])
    proposal = actions.propose("submit_campaign", {"contract": campaign.record()}, "session")
    contract = proposal["parameters"]["contract"]
    first, other = contract["steps"]
    assert "github-development" not in first["agent_guidance"]
    assert "Use one AMAZONIA identity" in first["agent_guidance"]
    assert "Okabe" in other["agent_guidance"]
    assert first["agent_guidance"] != other["agent_guidance"]
    assert Campaign.load(contract).fingerprint == proposal["parameters"]["fingerprint"]
    with pytest.raises(Blocked, match="prebuilt"):
        actions.propose("submit_campaign", {"contract": contract}, "session")


def test_native_egin_counters_are_used_without_inventing_tokens():
    from amazonia.egin_step import _usage_deltas
    assert _usage_deltas({"input_tokens": 100}, {"input_tokens": 130,
                                                 "output_tokens": 15}) == {
        "input_tokens": 30, "output_tokens": 15}
    assert _usage_deltas({}, {"not_a_counter": 100}) == {}


def test_failed_note_index_acknowledgement_does_not_replay_a_successful_turn(
        tmp_path, monkeypatch, capsys):
    from amazonia.chat import _acknowledge_behavior
    home = Home(tmp_path / "state", tmp_path / "vault")

    def unavailable(*_):
        raise Blocked("Storage temporarily unavailable")

    monkeypatch.setattr("amazonia.note_session.acknowledge", unavailable)
    _acknowledge_behavior(home, "blueberry", {"fingerprint": "a" * 64})
    assert "pending reconciliation" in capsys.readouterr().out


def test_reporting_visualization_hpc_guidance_fit_existing_budget(tmp_path):
    from amazonia.skills import code_guidance
    home = Home(tmp_path / "state", tmp_path / "vault")
    snapshot = code_guidance(home.store,
                             ["scientific-reporting", "visualization", "hpc"],
                             "coffee", "Prepare a collaborator-facing research report.")
    assert len(snapshot) <= 16000
    assert "PaperVizAgent" in snapshot and "#030014" in snapshot
