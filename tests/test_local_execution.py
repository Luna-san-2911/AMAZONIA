"""Trusted chat workspace permits bounded work without per-action confirmations."""
from pathlib import Path

import pytest

from amazonia.actions import Actions
from amazonia.home import Home
from amazonia import local_scripts
from amazonia.local_scripts import LocalWorkPermission
from amazonia.process import Result
from amazonia.storage import Blocked, checksum
from amazonia.presentation import describe


def fixture(tmp_path):
    home = Home(tmp_path / "state", tmp_path / "vault")
    workspace = tmp_path / "research"
    workspace.mkdir()
    script = workspace / "analysis.R"
    script.write_text("cat('analysis complete\\n')\n")
    program = tmp_path / "Rscript"
    program.write_bytes(b"test interpreter")
    home.local_work_permission = LocalWorkPermission(workspace)
    return home, script, program


def propose(actions, script, program, *, args=None, timeout=15):
    return actions.propose(
        "run_local_script", {
            "script": str(script), "interpreter": str(program),
            "args": [] if args is None else args, "timeout": timeout,
        }, "session")


def test_session_grant_runs_r_without_second_confirmation(tmp_path, monkeypatch, capsys):
    from amazonia.chat import _execute_prepared
    home, script, program = fixture(tmp_path)
    calls = []
    def fake_run(argv, **kwargs):
        calls.append((argv, kwargs))
        return Result(0, "analysis complete\n", "")
    monkeypatch.setattr(local_scripts, "run", fake_run)
    monkeypatch.setattr("builtins.input",
                        lambda prompt: pytest.fail("Repeated approval requested"))
    actions = Actions(home)
    rec = propose(actions, script, program, args=["--mode", "normal"])
    assert rec["status"] == "pending"
    assert rec["parameters"]["script_sha256"] == checksum(script)
    assert rec["parameters"]["workspace"] == str(script.parent.resolve())
    assert rec["parameters"]["interpreter"] == "rscript"
    assert "local OS user permissions" in describe(rec)
    assert home.local_work_permission.covers(rec, home.store)
    assert not calls
    results = _execute_prepared(home, actions, "session", [rec])
    assert results[0]["action"] == "run_local_script"
    assert results[0]["result"]["exit_code"] == 0
    assert len(calls) == 1
    assert calls[0][0] == [str(program), str(script), "--mode", "normal"]
    assert calls[0][1]["cwd"] == script.parent.resolve()
    assert calls[0][1]["timeout"] == 15
    assert calls[0][1]["env"].get("OLLAMA_API_KEY") is None
    assert home.local_work_permission.remaining_actions == 11
    assert not actions.pending("session")
    assert "Working in trusted workspace" in capsys.readouterr().out


def test_local_execution_requires_current_workspace_permission(tmp_path):
    home, script, program = fixture(tmp_path)
    home.local_work_permission = None
    with pytest.raises(Blocked, match="trusted chat workspace"):
        propose(Actions(home), script, program)


def test_script_changed_after_proposal_never_executes(tmp_path, monkeypatch):
    home, script, program = fixture(tmp_path)
    actions = Actions(home)
    rec = propose(actions, script, program)
    script.write_text("cat('changed')\n")
    monkeypatch.setattr(local_scripts, "run",
                        lambda *a, **kw: pytest.fail("Modified script executed"))
    with pytest.raises(Blocked, match="modified"):
        actions.execute(rec["id"], "session", rec["fingerprint"])
    assert actions.get(rec["id"], "session")["status"] == "needs_reconciliation"


def test_workspace_boundaries_and_script_runtime_are_enforced(tmp_path):
    home, script, program = fixture(tmp_path)
    actions = Actions(home)
    outside = tmp_path / "outside.R"
    outside.write_text("cat('outside')\n")
    with pytest.raises(Blocked, match="trusted workspace"):
        propose(actions, outside, program)
    with pytest.raises(ValueError, match="arguments"):
        propose(actions, script, program, args=["bad\nparameter"])
    with pytest.raises(ValueError, match="1-600"):
        propose(actions, script, program, timeout=3601)
    with pytest.raises(Blocked, match="Script type"):
        actions.propose("run_local_script", {
            "script": str(script), "interpreter": "python"}, "session")
    with pytest.raises(ValueError, match="script and its interpreter"):
        actions.propose("run_local_script", {"script": str(script)}, "session")
    with pytest.raises(ValueError, match="Local execution needs"):
        actions.propose("run_local_script", {"script": str(script), "interpreter": str(program),
                                             "shell": True}, "session")
    protected = home.vault.root / "private.R"
    protected.write_text("cat('secret')")
    with pytest.raises(Blocked, match="trusted workspace"):
        propose(actions, protected, program)
    link = script.parent / "shortcut.R"
    try:
        link.symlink_to(script)
    except OSError:
        pytest.skip("Symlinks unavailable")
    with pytest.raises(Blocked, match="symlinked"):
        propose(actions, link, program)


def test_permission_consumed_once_and_exhaustion_never_asks_to_execute(
        tmp_path, monkeypatch, capsys):
    from amazonia.chat import _execute_prepared
    home, script, program = fixture(tmp_path)
    home.local_work_permission = LocalWorkPermission(script.parent, max_actions=1)
    actions = Actions(home)
    monkeypatch.setattr(local_scripts, "run",
                        lambda *a, **kw: Result(0, "done", ""))
    monkeypatch.setattr("builtins.input",
                        lambda question: pytest.fail("Permission re-approval requested"))
    first = propose(actions, script, program)
    _execute_prepared(home, actions, "session", [first])
    assert home.local_work_permission.remaining_actions == 0
    second = propose(actions, script, program)
    assert not home.local_work_permission.covers(second, home.store)
    _execute_prepared(home, actions, "session", [second])
    assert actions.get(second["id"], "session")["status"] == "rejected"
    assert "session limit was reached" in capsys.readouterr().out


def test_local_script_filters_secrets_and_retains_failure_receipts(tmp_path, monkeypatch):
    home, script, program = fixture(tmp_path)
    monkeypatch.setenv("OLLAMA_API_KEY", "secret")
    monkeypatch.setenv("GITHUB_TOKEN", "secret")
    monkeypatch.setenv("R_LIBS_USER", "/tmp/r-project-libs")
    calls = []
    def fake_run(argv, **kwargs):
        calls.append(kwargs)
        return Result(1, "", "R stopped with an error")
    monkeypatch.setattr(local_scripts, "run", fake_run)
    actions = Actions(home)
    rec = propose(actions, script, program)
    with pytest.raises(Blocked, match="No automatic retry"):
        actions.execute(rec["id"], "session", rec["fingerprint"])
    assert len(calls) == 1
    assert "OLLAMA_API_KEY" not in calls[0]["env"]
    assert "GITHUB_TOKEN" not in calls[0]["env"]
    assert calls[0]["env"]["R_LIBS_USER"] == "/tmp/r-project-libs"
    assert actions.get(rec["id"], "session")["status"] == "needs_reconciliation"
    saved = home.store.items("local_run_receipts")
    assert len(saved) == 1 and saved[0]["status"] == "failed"
    assert Path(saved[0]["stderr_log"]).read_text() == "R stopped with an error"


def test_model_selected_nonlocal_actions_still_require_review(tmp_path, monkeypatch):
    from amazonia.chat import _execute_prepared
    home, script, program = fixture(tmp_path)
    actions = Actions(home)
    rec = actions.propose("remember", {"project": "blueberry", "text": "Keep this"},
                          "session")
    assert not home.local_work_permission.covers(rec, home.store)
    reviews = []
    monkeypatch.setattr("amazonia.chat._confirm_action",
                        lambda *args: reviews.append(args[-1]["id"]))
    _execute_prepared(home, actions, "session", [rec])
    assert reviews == [rec["id"]]
    assert actions.get(rec["id"], "session")["status"] == "pending"


def test_code_task_can_reuse_trusted_workspace_budget_without_role_routing(
        tmp_path):
    home, script, program = fixture(tmp_path)
    repo = script.parent / "git-repo"
    repo.mkdir()
    home.store.put("projects", "myproject", {
        "id": "myproject", "path": str(repo), "head": "a" * 40})
    rec = Actions(home).propose("code_task", {
        "project": "myproject", "task_id": "repair-tests",
        "objective": "Fix tests and verify worktree", "write": True,
        "timeout": 300}, "session")
    assert home.local_work_permission.covers(rec, home.store)
    other = home.store.get("projects", "myproject")
    other["path"] = str(tmp_path / "outside")
    home.store.put("projects", "myproject", other)
    assert not home.local_work_permission.covers(rec, home.store)
