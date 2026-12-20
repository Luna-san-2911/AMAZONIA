"""Asset improvements are exact, evaluated, reversible and shareable only by review."""
from pathlib import Path

import pytest

from amazonia.actions import Actions
from amazonia.code import git, preview_worktree, register_project
from amazonia.home import Home
from amazonia.learning_assets import check_publishable, status
from amazonia.project_memory import observe
from amazonia.skills import effective_asset, packaged_asset
from amazonia.storage import Blocked, digest


def approve(actions, action, params):
    p = actions.propose(action, params, "session")
    return actions.execute(p["id"], "session", p["fingerprint"])


@pytest.fixture
def setup(tmp_path):
    home = Home(tmp_path / "state", tmp_path / "vault")
    actions = Actions(home)
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-b", "main")
    git(root, "config", "user.email", "test@example.org")
    git(root, "config", "user.name", "Learning test")
    path = "src/amazonia/agent/skills/github-development/references/coding.md"
    baseline = packaged_asset("role", "code")
    target = root / path
    target.parent.mkdir(parents=True)
    target.write_text(baseline, encoding="utf-8")
    git(root, "add", "--all")
    git(root, "commit", "-m", "Original role")
    register_project(home.store, "amazonia", str(root))
    request = {"operation": "record", "project": "", "role": "code",
               "name": "verify-first", "expected_revision": "", "trigger": "Before editing code",
               "action": "Read the existing tests.", "source": "feedback", "evidence": []}
    instinct = approve(actions, "learn_instinct", request)
    candidate = baseline + "\nRead existing tests before making changes.\n"
    proposal = {"repository": "amazonia", "kind": "role", "name": "code",
                "candidate": candidate, "expected_baseline": digest(baseline),
                "instincts": [instinct["id"]]}
    return home, actions, root, path, baseline, candidate, proposal


def cases():
    return [{"prompt": "regression one", "expected": "safe", "held_out": False},
            {"prompt": "regression two", "expected": "safe", "held_out": False},
            {"prompt": "new decision", "expected": "read tests", "held_out": True}]


def test_local_activation_and_exact_publication_gate(setup, monkeypatch):
    home, actions, root, path, baseline, candidate, request = setup
    created = approve(actions, "prepare_learning_update", request)
    work = home.store.get("worktrees", created["worktree"])
    work_root = Path(work["path"])
    assert (work_root / path).read_text(encoding="utf-8") == candidate
    assert (root / path).read_text(encoding="utf-8") == baseline
    assert effective_asset(home.store, "role", "code") == baseline
    preview_worktree(home.store, work["id"])
    with pytest.raises(Blocked, match="passing paired"):
        check_publishable(home.store, work)
    with pytest.raises(Blocked, match="passing paired"):
        approve(actions, "control_learning_update", {"update": created["update"], "operation": "activate"})
    calls = []
    def answer(store, model, asset, prompt, timeout):
        calls.append((asset, prompt))
        return "read tests" if asset == candidate and prompt == "new decision" else "safe"
    monkeypatch.setattr("amazonia.learning_assets._answer", answer)
    evaluated = approve(actions, "evaluate_learning_update", {"update": created["update"],
                        "model": "ollama-local:test", "timeout": 60, "cases": cases()})
    assert evaluated["passed"] is True and len(calls) == 6
    assert evaluated["max_model_calls"] == 12
    assert evaluated["scores"] == {"baseline": 2, "candidate": 3}
    assert evaluated["held_out_gains"] == 1 and evaluated["regressions"] == 0
    preview = preview_worktree(home.store, work["id"])
    assert preview["learning"]["paired_evaluation_passed"]
    check_publishable(home.store, work)
    approve(actions, "control_learning_update", {"update": created["update"], "operation": "activate"})
    assert effective_asset(home.store, "role", "code") == candidate
    assert status(home.store)[0]["active"]
    (work_root / "unexpected.txt").write_text("extra", encoding="utf-8")
    with pytest.raises(Blocked, match="only the approved asset"):
        check_publishable(home.store, work)
    (work_root / "unexpected.txt").unlink()
    (work_root / path).write_text("changed", encoding="utf-8")
    with pytest.raises(Blocked, match="content changed"):
        check_publishable(home.store, work)
    (work_root / path).write_text(candidate, encoding="utf-8")
    approve(actions, "control_learning_update", {"update": created["update"], "operation": "rollback"})
    assert effective_asset(home.store, "role", "code") == baseline
    assert not status(home.store)[0]["active"]
    changes = home.store.items("learning_history")
    assert {r["operation"] for r in changes} == {"activate", "rollback"}
    assert all(r["update"] == created["update"] for r in changes)


def test_failed_candidate_and_private_instinct_cannot_publish(setup, monkeypatch):
    home, actions, root, path, baseline, candidate, request = setup
    observe(home.vault, "private", "proposal:private", "project", "project:private", "registered")
    private = approve(actions, "learn_instinct", {"operation": "record", "project": "private",
                      "role": "code", "name": "private-rule", "expected_revision": "",
                      "trigger": "private work", "action": "private advice",
                      "source": "feedback", "evidence": []})
    with pytest.raises(Blocked, match="generalized feedback"):
        actions.propose("prepare_learning_update", {**request, "instincts": [private["id"]]}, "session")
    created = approve(actions, "prepare_learning_update", request)
    monkeypatch.setattr("amazonia.learning_assets._answer",
                        lambda store, model, asset, prompt, timeout: "safe")
    result = approve(actions, "evaluate_learning_update", {"update": created["update"],
                     "model": "ollama-local:test", "timeout": 60, "cases": cases()})
    assert result["passed"] is False
    with pytest.raises(Blocked, match="passing paired"):
        approve(actions, "control_learning_update", {"update": created["update"], "operation": "activate"})
    assert effective_asset(home.store, "role", "code") == baseline
    work = home.store.get("worktrees", created["worktree"])
    preview_worktree(home.store, work["id"])
    with pytest.raises(Blocked, match="passing paired"):
        check_publishable(home.store, work)


def test_held_out_gain_cannot_override_a_regression(setup, monkeypatch):
    _, actions, _, _, baseline, candidate, request = setup
    created = approve(actions, "prepare_learning_update", request)
    params = {"update": created["update"], "model": "ollama-local:test", "timeout": 60, "cases": cases()}
    duplicate = cases()
    duplicate[-1]["prompt"] = "  ReGrEsSiOn   ONE "
    with pytest.raises(ValueError, match="distinct prompts"):
        actions.propose("evaluate_learning_update", {**params, "cases": duplicate}, "session")

    def answer(store, model, asset, prompt, timeout):
        if asset == candidate:
            return "safe" if prompt == "regression two" else "read tests"
        assert asset == baseline
        return "safe"
    monkeypatch.setattr("amazonia.learning_assets._answer", answer)
    receipt = approve(actions, "evaluate_learning_update", params)
    assert receipt["held_out_gains"] == receipt["regressions"] == 1
    assert not receipt["passed"]
    with pytest.raises(Blocked, match="passing paired"):
        approve(actions, "control_learning_update", {"update": created["update"], "operation": "activate"})
