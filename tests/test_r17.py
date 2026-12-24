import json
import sys

import pytest

from amazonia.actions import Actions
from amazonia.cli import main
from amazonia.core_tools import _context_tools
from amazonia.git_worktrees import git
from amazonia.home import Home
from amazonia.project_plan import plan_view, save_plan
from amazonia.storage import Blocked


def project(tmp_path):
    home = Home(tmp_path / "state", tmp_path / "vault")
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init")
    git(repo, "-c", "user.name=R17 fixture", "-c", "user.email=fixture@example.invalid",
        "commit", "--allow-empty", "-m", "fixture")
    actions = Actions(home)
    proposal = actions.propose("register_project", {"project": "cedar", "directory": str(repo)}, "owner")
    return home, actions, proposal


def cli(monkeypatch, capsys, home, *args):
    monkeypatch.setattr(sys, "argv", ["amazonia", "project-plan", "cedar", "--state",
                                      str(home.store.root), *map(str, args)])
    code = main()
    captured = capsys.readouterr()
    return code, captured


def test_plan_cli_revision_and_project_dependency_lifecycle(tmp_path, monkeypatch, capsys):
    home, actions, registration = project(tmp_path)
    home.store.put("runtime", "vault", {"path": str(home.vault.root)})
    home.store.put("project_memory", "cedar", {"project": "cedar"})
    proposal = registration["id"]
    source = tmp_path / "plan.json"
    source.write_text(json.dumps({"tasks": [
        {"id": "review", "objective": "Review the design", "depends_on": ["design"]},
        {"id": "design", "objective": "Design the check", "depends_on": ["register"]},
        {"id": "register", "objective": "Register the repository", "proposal": proposal},
    ]}), encoding="utf-8-sig")
    code, output = cli(monkeypatch, capsys, home, "--apply", source, "--expect", 0)
    assert code == 0 and json.loads(output.out)["revision"] == 1
    assert cli(monkeypatch, capsys, home, "--apply", source, "--expect", 0)[0] == 1
    assert actions.get(proposal, "owner")["status"] == "pending"
    before = plan_view(actions, "cedar")
    assert [row["status"] for row in before["tasks"]] == [
        "pending", "waiting_for_dependencies", "waiting_for_dependencies"]
    actions.execute(proposal, "owner", registration["fingerprint"])
    reopened = Home(home.store.root, home.vault.root)
    view = _context_tools(reopened, "new-session")[0]("brief", "cedar", "plan")
    assert view["ready"] == ["design"] and view["revision"] == 1
    assert view["tasks"][0]["status"] == "complete"
    assert view["tasks"][-1]["blocked_by"] == ["design"]
    assert "directory" not in json.dumps(view) and "owner" not in json.dumps(view)
    code, output = cli(monkeypatch, capsys, home)
    assert code == 0 and json.loads(output.out) == view
    row = reopened.store.get("proposals", proposal)
    row["result"]["head"] = "changed"
    reopened.store.put("proposals", proposal, row)
    assert plan_view(Actions(reopened), "cedar")["ready"] == []


@pytest.mark.parametrize("dependencies", [["b"], ["missing"]])
def test_plan_rejects_invalid_graph(tmp_path, dependencies):
    home = Home(tmp_path / "state", tmp_path / "vault")
    home.store.put("projects", "cedar", {"id": "cedar"})
    actions = Actions(home)
    with pytest.raises(ValueError, match="cycle|Unknown plan dependency"):
        save_plan(actions, "cedar", {"tasks": [
            {"id": "a", "objective": "First", "depends_on": dependencies},
            {"id": "b", "objective": "Second", "depends_on": ["a"]},
        ]}, expected=0)
    assert plan_view(actions, "cedar")["revision"] == 0


def test_plan_rejects_cross_project_proposal(tmp_path):
    home, actions, registration = project(tmp_path)
    home.store.put("projects", "maple", {"id": "maple"})
    with pytest.raises(Blocked, match="from this project"):
        save_plan(actions, "maple", {"tasks": [
            {"id": "a", "objective": "Register", "proposal": registration["id"]},
        ]}, expected=0)


def test_engineering_plan_scopes_requirements_to_approved_check(tmp_path, monkeypatch):
    home, actions, _ = project(tmp_path)
    home.store.put("projects", "cedar", {"id": "cedar"})
    proposal = {"id": "coding", "session": "owner", "action": "code_task",
                "status": "pending", "fingerprint": "fixture",
                "parameters": {"project": "cedar", "write": True,
                               "objective": "Make verify.py pass",
                               "preflight_tests": [["python", "verify.py"]],
                               "verification_paths": ["verify.py"]}}
    home.store.put("proposals", "coding", proposal)
    monkeypatch.setattr(actions, "get", lambda *_: proposal)
    engineering = {"acceptance": "Make verify.py pass", "questions": ["Which edge case?"],
                   "glossary": {"clamp": "Constrain a value to a closed interval"},
                   "decisions": ["Keep the existing API"], "failing_example": "clamp(-5) returns -5"}
    task = {"id": "repair", "objective": "Repair bounds", "proposal": "coding",
            "engineering": engineering}
    save_plan(actions, "cedar", {"tasks": [task]}, expected=0)
    row, = plan_view(actions, "cedar")["tasks"]
    assert row["engineering"] == engineering and row["status"] == "pending"
    engineering["acceptance"] = "A different check passes"
    with pytest.raises(Blocked, match="new coding proposal"):
        save_plan(actions, "cedar", {"tasks": [task]}, expected=1)
    assert plan_view(actions, "cedar")["revision"] == 1
