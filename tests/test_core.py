import json
from dataclasses import replace
from pathlib import Path
import pytest
from amazonia.storage import Store, Blocked, ident, contained, write_json, read_json, lock
from amazonia.routing import TaskShape, route
from amazonia.models import Campaign, Step, Resources
from amazonia.memory import Vault, acknowledge
from amazonia.skills import preferences, set_preferences, skill, available_skills
from amazonia.evolution import EvolutionPolicy, save_policy, due_policies


def test_routes_single_agent_first():
    assert route(TaskShape("status")).workers == 0
    assert route(TaskShape("code", independent_parts=8, sequential=False)).workers == 1
    assert route(TaskShape("research", independent_parts=5, sequential=False),
                 worker_budget=3).workers == 3
    assert route(TaskShape("research", independent_parts=5, sequential=False,
                           tool_heavy=True)).workers == 1
    assert route(TaskShape("research", independent_parts=5,
                           sequential=True)).workers == 1


def test_path_and_crash_safe_storage(tmp_path):
    store = Store(tmp_path / "state")
    with pytest.raises(ValueError):
        ident("../oops")
    with pytest.raises(Blocked):
        contained(store.root, tmp_path / "elsewhere")
    store.put("kind", "key", {"value": 42})
    assert store.get("kind", "key")["value"] == 42
    with lock(store.root / "test-lock"):
        with pytest.raises(Blocked):
            with lock(store.root / "test-lock"):
                pass
    assert not (store.root / "test-lock").exists()
    store.path("kind", "corrupt").parent.mkdir(parents=True, exist_ok=True)
    store.path("kind", "corrupt").write_text("{oops")
    with pytest.raises(json.JSONDecodeError):
        store.get("kind", "corrupt")


def test_contract_rejects_cycles_and_duplicate_outputs(campaign_factory):
    c = campaign_factory()
    assert Campaign.load(c.record()).fingerprint == c.fingerprint
    with pytest.raises(ValueError):
        replace(c, steps=[replace(c.steps[0], depends=["prepare"])])
    with pytest.raises(ValueError):
        Campaign.load({**c.record(), "steps": [
            {**c.record()["steps"][0], "outputs": ["a", "a"]}]})
    with pytest.raises(ValueError):
        Campaign.load({**c.record(), "steps": [
            {**c.record()["steps"][0], "outputs": ["../../etc"]}]})


def test_memory_ack_requires_digest(tmp_path):
    store = Store(tmp_path / "state")
    vault = Vault(tmp_path / "vault", store)
    update = {"id": "observation-01", "project": "coffee",
              "text": "Observed a reproducible failure", "source": "mock-cluster"}
    store.put("knowledge_outbox", update["id"], update)
    receipt = vault.import_update(update)
    assert "Observed a reproducible failure" in vault.retrieve("coffee", "failure")
    with pytest.raises(Blocked):
        acknowledge(store, {**receipt, "digest": "bad"})
    acknowledge(store, receipt)
    acknowledge(store, receipt)
    assert store.get("knowledge_outbox", update["id"]) is None
    assert store.get("knowledge_ack", update["id"]) == receipt
    with pytest.raises(Blocked):
        vault.import_update({**update, "text": "different payload"})


def test_skills_and_accessible_preferences(tmp_path):
    store = Store(tmp_path / "state")
    assert preferences(store)["palette_policy"] == "colorblind-friendly"
    assert "Okabe" in skill("visualization")
    assert {"hpc", "genomics", "statistics", "software-onboarding",
            "environment-management", "workspace-management",
            "github-development"} <= set(available_skills())
    assert set_preferences(store, {"r_theme": "theme_user_custom.R"})["r_theme"] == "theme_user_custom.R"
    with pytest.raises(ValueError):
        set_preferences(store, {"unrelated_setting": "off"})


def test_evolution_policy_is_opt_in(tmp_path):
    store = Store(tmp_path / "state")
    p = EvolutionPolicy(id="code-quality", target="code", objective="Improve tests",
                        interval_hours=168, max_generations=3,
                        max_api_cost=2.0, max_evaluations=5)
    save_policy(store, p)
    assert due_policies(store)
    with pytest.raises(ValueError):
        EvolutionPolicy(id="bad", target="code", objective="test",
                        interval_hours=0, max_generations=1,
                        max_api_cost=1.0, max_evaluations=1)
