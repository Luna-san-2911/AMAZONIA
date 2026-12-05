"""Entire provenance stays optional, scoped and local unless the researcher uploads."""
import json
import subprocess
from pathlib import Path

import pytest

from amazonia.storage import Blocked, Store
from amazonia import entire_agent
from amazonia.entire_capture import emit_turn


@pytest.fixture
def git_repo(tmp_path, monkeypatch):
    repo = tmp_path / "research"
    repo.mkdir()
    subprocess.run(["git", "init", "-b", "main", str(repo)], check=True,
                   capture_output=True, timeout=15)
    # A real registered code project has a committed HEAD. An empty Git repo
    # cannot compare the agent worktree to HEAD for modified-file provenance.
    (repo / "README.md").write_text("Research code test\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "README.md"], check=True, timeout=15)
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=Test",
                    "-c", "user.email=test@example.org", "commit", "-m", "Initial state"],
                   check=True, capture_output=True, timeout=15)
    monkeypatch.chdir(repo)
    return repo


def test_entire_external_agent_reports_v1_and_fails_closed_by_default(git_repo, capsys):
    assert entire_agent.main(["info"]) == 0
    metadata = json.loads(capsys.readouterr().out)
    assert metadata["name"] == "amazonia"
    assert metadata["protocol_version"] == 1
    assert metadata["capabilities"]["hooks"]
    assert entire_agent.main(["are-hooks-installed"]) == 0
    assert json.loads(capsys.readouterr().out)["installed"] is False


def test_entire_manual_push_policy_is_written_inside_git_common_dir(git_repo, capsys):
    assert entire_agent.main(["install-hooks"]) == 0
    installed = json.loads(capsys.readouterr().out)
    assert installed["hooks_installed"] == 4
    flag = git_repo / ".git" / "amazonia-entire-enabled"
    policy = git_repo / ".git" / "entire" / "checkpoint-push-policy"
    assert flag.read_text() == "local-only\n"
    assert policy.read_text() == "manual\n"
    assert entire_agent.main(["are-hooks-installed"]) == 0
    assert json.loads(capsys.readouterr().out)["installed"] is True
    assert entire_agent.main(["uninstall-hooks"]) == 0
    assert not flag.exists()
    assert policy.read_text() == "manual\n"


def test_native_egin_checkpoint_capture_is_optin(git_repo, monkeypatch):
    store = Store(git_repo.parent / "state")
    work = {"path": str(git_repo)}
    store.put("egin_sessions", "session1",
              {"status": "done", "inflight": False,
               "messages": [{"role": "assistant", "content": "verified"}],
               "events": [{"type": "done", "text": "verified"}],
               "stats": {"model_calls": 1}})
    assert emit_turn(store, "code", work, "session1") == {"status": "off"}
    store.put("entire_capture_permissions", "code", {"enabled": True})
    with pytest.raises(Blocked, match="local hooks"):
        emit_turn(store, "code", work, "session1")
    assert entire_agent.main(["install-hooks"]) == 0
    monkeypatch.setattr("amazonia.managed_clients.client_command",
                        lambda state, kind: ["entire"] if kind == "entire" else None)
    calls = []
    def runner(argv, **kwargs):
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 0, b"", b"")
    outcome = emit_turn(store, "code", work, "session1", runner=runner)
    assert outcome["status"] == "captured_locally"
    saved = git_repo / ".git" / "amazonia-entire-sessions" / "session1.json"
    assert saved.is_file()
    assert json.loads(saved.read_text())["messages"][0]["content"] == "verified"
    assert len(calls) == 3
    assert all("hooks" in row for row in calls)
    assert all(row[0] == "entire" for row in calls)
    # Subsequent turns continue the same session; no duplicate session-start.
    again = emit_turn(store, "code", work, "session1", runner=runner)
    assert again["status"] == "captured_locally"
    assert [cmd[-1] for cmd in calls] == [
        "session-start", "turn-start", "stop", "turn-start", "stop"]
    (git_repo / ".git" / "entire" / "checkpoint-push-policy").write_text("automatic\n")
    with pytest.raises(Blocked, match="manual checkpoint"):
        emit_turn(store, "code", work, "session1", runner=runner)
    assert len(calls) == 5


def test_entire_checkpoint_path_cannot_escape_repo(git_repo):
    from amazonia.entire_agent import _safe_ref, session_file
    path = session_file(git_repo, "safe")
    assert _safe_ref(path, git_repo) == path
    with pytest.raises(Blocked, match="inside"):
        _safe_ref(git_repo.parent / "secret.json", git_repo)
