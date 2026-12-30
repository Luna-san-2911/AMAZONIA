"""Continuous learning is evidence-scoped, reviewable and shared by the existing roles."""
from dataclasses import replace
from pathlib import Path

import pytest

from amazonia.actions import Actions
from amazonia.core_tools import create_tools
from amazonia.home import Home
from amazonia.learning import evidence, guidance, scoped_instincts
from amazonia.project_memory import observe
from amazonia.storage import Blocked, digest


def approve(actions, action, params):
    proposal = actions.propose(action, params, "session")
    return actions.execute(proposal["id"], "session", proposal["fingerprint"])


def known(home, project):
    observe(home.vault, project, "proposal:" + project + "-registered",
            "project", "project:" + project, "registered")


def feedback(project="", role="code", name="portable-paths"):
    return {"operation": "record", "project": project, "role": role,
            "name": name, "expected_revision": "",
            "trigger": "Portable path handling", "action": "Use the platform-aware path resolver.",
            "source": "feedback", "evidence": []}


def test_verified_learning_is_scoped_versioned_and_approved(tmp_path):
    home = Home(tmp_path / "state", tmp_path / "vault")
    actions = Actions(home)
    known(home, "blueberry")
    known(home, "coffee")
    for n in (1, 2):
        observe(home.vault, "blueberry", "proposal:fail-" + str(n),
                "code", "code:matrix", "failed")
    observe(home.vault, "blueberry", "proposal:fixed", "code", "code:matrix",
            "verified", independently_verified=True, evidence="preflight:matrix")
    recovery = next(r for r in evidence(home.store, "blueberry") if r["type"] == "verified_recovery")
    request = {**feedback("blueberry"), "source": "verified", "evidence": [recovery["id"]]}
    with pytest.raises(Blocked, match="same-project"):
        actions.propose("learn_instinct", {**request, "project": "coffee"}, "session")
    with pytest.raises(Blocked, match="same-project"):
        actions.propose("learn_instinct", {**request, "project": ""}, "session")
    pending = actions.propose("learn_instinct", request, "session")
    assert home.store.items("instincts") == []
    with pytest.raises(Blocked):
        actions.execute(pending["id"], "session", "wrong")
    row = actions.execute(pending["id"], "session", pending["fingerprint"])
    assert row["active"] and row["support_count"] == 1
    assert scoped_instincts(home.store, "coffee", "code") == []
    assert scoped_instincts(home.store, "blueberry", "scout") == []
    assert scoped_instincts(home.store, "blueberry", "code", "portable path")[0]["revision"] == row["revision"]
    assert "platform-aware" in guidance(home.store, "code", "blueberry", "portable path")
    view = home.vault.root / "Projects" / "blueberry" / "_AMAZONIA" / "Instincts.md"
    assert "not scientific validation" in view.read_text(encoding="utf-8")
    with pytest.raises(Blocked, match="revision changed"):
        actions.propose("learn_instinct", request, "session")
    retired = approve(actions, "learn_instinct",
                      {k: v for k, v in request.items()
                       if k in {"project", "role", "name"}} |
                      {"operation": "retire", "expected_revision": row["revision"]})
    assert not retired["active"]
    assert scoped_instincts(home.store, "blueberry", "code") == []
    assert home.store.get("instinct_versions", row["revision"])["active"]


def test_global_feedback_is_role_specific_and_view_preserves_human_edits(tmp_path):
    home = Home(tmp_path / "state", tmp_path / "vault")
    actions = Actions(home)
    known(home, "coffee")
    row = approve(actions, "learn_instinct", feedback())
    assert row["source"] == "feedback" and row["support_count"] == 0
    assert scoped_instincts(home.store, "coffee", "code")
    assert not scoped_instincts(home.store, "coffee", "core")
    view = home.vault.root / "Learning" / "Instincts.md"
    view.write_text("My own edit", encoding="utf-8")
    next_row = approve(actions, "learn_instinct",
                       {**feedback(), "expected_revision": row["revision"],
                        "action": "Use pathlib and existing platform helpers."})
    assert next_row["view_status"] == "needs_reconciliation"
    assert view.read_text(encoding="utf-8") == "My own edit"


def test_coding_approval_freezes_guidance_and_keeps_tool_count(tmp_path, monkeypatch):
    home = Home(tmp_path / "state", tmp_path / "vault")
    actions = Actions(home)
    known(home, "coffee")
    # The code_task preflight requires a registered repository and a verified Egin binary (precondition guard).
    home.store.put("projects", "coffee", {"id": "coffee", "path": str(tmp_path), "head": "0" * 40})
    monkeypatch.setattr("amazonia.project_worker.verified_binary", lambda *_: (tmp_path / "egin", "a" * 64))
    first = approve(actions, "learn_instinct", feedback("coffee"))
    pending = actions.propose("code_task", {"project": "coffee", "task_id": "fix",
                             "objective": "Portable path handling", "model": "ollama-local:test",
                             "skills": ["hpc"]}, "session")
    frozen = pending["parameters"]["guidance_snapshot"]
    assert "platform-aware path resolver" in frozen
    approve(actions, "learn_instinct",
            {**feedback("coffee"), "expected_revision": first["revision"], "action": "Use revised guidance."})
    seen = {}
    def worker(store, **kwargs):
        seen.update(kwargs)
        return {"scientifically_validated": False}
    monkeypatch.setattr("amazonia.project_worker.run_worker", worker)
    actions.execute(pending["id"], "session", pending["fingerprint"])
    assert frozen in seen["objective"]
    assert "Use revised guidance" not in seen["objective"]
    assert "guidance_snapshot" not in seen
    tools = {fn.__name__: fn for fn in create_tools(home, actions, "session")}
    assert len(tools) == 8
    assert tools["read_context"]("instincts", "coffee", role="code")[0]["action"] == "Use revised guidance."
    asset = tools["skill_library"]("asset", "code", "role")
    assert asset["revision"] == digest(asset["content"])


def test_remote_code_steps_freeze_separate_guidance_without_changing_legacy_contracts(tmp_path, campaign_factory):
    from amazonia.models import Campaign
    from amazonia.remote import Host
    home = Home(tmp_path / "home", tmp_path / "vault")
    actions = Actions(home)
    base = campaign_factory(workspace="/authorized/path/sample")
    known(home, base.project)
    host = Host(base.host, base.host, "/authorized/path", "a" * 40)
    home.store.put("hosts", base.host, {"host": vars(host)})
    approve(actions, "learn_instinct", feedback(base.project))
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
    assert "platform-aware path resolver" in first["agent_guidance"]
    # Both workers receive scoped advisory context; the model decides relevance.
    assert "platform-aware path resolver" in other["agent_guidance"]
    assert first["agent_guidance"] != other["agent_guidance"]
    assert Campaign.load(contract).fingerprint == proposal["parameters"]["fingerprint"]
    with pytest.raises(Blocked, match="prebuilt"):
        actions.propose("submit_campaign", {"contract": contract}, "session")


def test_behavioral_guidance_is_not_repeated_before_it_changes(tmp_path):
    from amazonia.learning import session_guidance, acknowledge_session_guidance
    home = Home(tmp_path / "state", tmp_path / "vault")
    first, receipt = session_guidance(home.store, "blueberry-chat", "core", "", "hello")
    assert first and receipt
    # A failed model invocation does not acknowledge the content.
    again, pending = session_guidance(home.store, "blueberry-chat", "core", "", "hello")
    assert again == first and pending == receipt
    acknowledge_session_guidance(home.store, "blueberry-chat", receipt)
    assert session_guidance(home.store, "blueberry-chat", "core", "", "hello") == ("", None)
    # The other conversation is independent.
    assert session_guidance(home.store, "coffee-chat", "core", "", "hello")[0] == first
    known(home, "coffee")
    text, revised = session_guidance(home.store, "blueberry-chat", "core", "coffee", "hello")
    assert text and revised["fingerprint"] != receipt["fingerprint"]


def test_native_egin_counters_are_used_without_inventing_tokens():
    from amazonia.egin_step import _usage_deltas
    assert _usage_deltas({"input_tokens": 100}, {"input_tokens": 130,
                                                 "output_tokens": 15}) == {
        "input_tokens": 30, "output_tokens": 15}
    assert _usage_deltas({}, {"not_a_counter": 100}) == {}


def test_failed_learning_acknowledgement_does_not_replay_a_successful_turn(
        tmp_path, monkeypatch, capsys):
    from amazonia.chat import _acknowledge_behavior
    home = Home(tmp_path / "state", tmp_path / "vault")

    def unavailable(*_):
        raise Blocked("Storage temporarily unavailable")

    monkeypatch.setattr("amazonia.learning.acknowledge_session_guidance", unavailable)
    _acknowledge_behavior(home, "blueberry", {"fingerprint": "a" * 64})
    assert "pending reconciliation" in capsys.readouterr().out


def test_learning_catalog_does_not_filter_paraphrases_and_paginates(tmp_path):
    home = Home(tmp_path / "state", tmp_path / "vault")
    actions = Actions(home)
    known(home, "coffee")
    known(home, "blueberry")
    for i in range(10):
        approve(actions, "learn_instinct", feedback("coffee", name=f"lesson-{i}"))
    private = approve(actions, "learn_instinct", feedback("blueberry"))
    tools = {fn.__name__: fn for fn in create_tools(home, actions, "session")}
    read = tools["read_context"]
    first = read("instincts", "coffee", role="code")
    second = read("instincts", "coffee", query="page:2", role="code")
    assert len(first) == 8 and len(second) == 2
    assert not ({r["id"] for r in first} & {r["id"] for r in second})
    assert read("instincts", "coffee", query="filesystem portability", role="code") == first
    assert read("instincts", "coffee", query="id:" + second[0]["id"], role="code") == [second[0]]
    assert read("instincts", "coffee", query="id:" + private["id"], role="code") == []
    assert read("instincts", "coffee", role="scout") == []
    assert "full set exceeds guidance budget" in guidance(home.store, "code", "coffee", "unrelated wording")
    assert guidance(home.store, "code", "coffee", "first wording") == guidance(
        home.store, "code", "coffee", "different wording")


def test_reporting_visualization_hpc_guidance_fit_existing_budget(tmp_path):
    from amazonia.skills import code_guidance
    home = Home(tmp_path / "state", tmp_path / "vault")
    known(home, "coffee")
    snapshot = code_guidance(home.store,
                             ["scientific-reporting", "visualization", "hpc"],
                             "coffee", "Prepare a collaborator-facing research report.")
    assert len(snapshot) <= 16000
    assert "PaperVizAgent" in snapshot and "#030014" in snapshot
