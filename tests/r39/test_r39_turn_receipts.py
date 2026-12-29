import time
import pytest
from amazonia import project_worker as worker
from amazonia.actions import Actions
from amazonia.run_facts import turn_lines
from amazonia.storage import Blocked
from r38.conftest import binary  # noqa: F401
from r39.test_r39_continuation import approved, execute, key, repo, scripted  # noqa: F401


def test_a_failed_run_reports_its_worktree_changes(home, repo, scripted, binary, monkeypatch):
    monkeypatch.setenv("AMAZONIA_MODEL", "ollama-local:fixture")
    def broken(*args, **kwargs):
        raise Blocked("Worker time budget exhausted")
    monkeypatch.setattr(worker, "capture_turn", broken)
    rec = execute(home, approved(home, "Alpha first step"))
    assert rec["status"] in {"failed", "needs_reconciliation"}
    view = Actions(home).receipt(rec["id"], "replay")
    files = view["worktree_changes"]["changes"]["files"]
    assert [row["path"] for row in files] == ["alpha.txt"]
    assert files[0]["added"] == 1
    assert view["worktree_changes"]["snapshot_runs"] == [0]


def test_turn_lines_show_the_completed_run(home, repo, scripted, binary, monkeypatch):
    monkeypatch.setenv("AMAZONIA_MODEL", "ollama-local:fixture")
    home.store.put("user_turns", "replay", {"at": time.time() - 1})
    rec = execute(home, approved(home, "Alpha first step"))
    lines = turn_lines(home.store, "replay")
    assert lines[1] == "code_task " + rec["id"] + " (fix-1): completed"
    assert "  alpha.txt  added  +1 -0" in lines
    assert "  tests run: none" in lines


def test_an_earlier_turn_is_not_shown(home, repo, scripted, binary, monkeypatch):
    monkeypatch.setenv("AMAZONIA_MODEL", "ollama-local:fixture")
    home.store.put("user_turns", "replay", {"at": time.time() + 3600})
    rec = execute(home, approved(home, "Alpha first step"))
    assert turn_lines(home.store, "replay") == []
