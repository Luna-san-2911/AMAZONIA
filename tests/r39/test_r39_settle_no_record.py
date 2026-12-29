"""A7: `amazonia code-task abandon` settles a stuck code_task proposal that has no worker record.

A run that died before its worker started (or a probe like the ones in the live log) leaves a
proposal `executing` or `needs_reconciliation` and nothing in worker_runs. The owner abandons it
in the terminal; `accept` has nothing to accept.
"""
from __future__ import annotations

import time
from pathlib import Path

import pytest

from amazonia.git_worktrees import prepare_worktree
from amazonia.storage import Blocked
from amazonia.worker_settle import settle

from r38.conftest import binary  # noqa: F401 - placeholder Egin binary fixture

from .test_r39_continuation import approved, execute, key
from .test_r39_worker_settle import repo, run_cli, steps  # noqa: F401 - fixtures


def orphan(home, status="needs_reconciliation", objective="print('hello')", task_id="fix-1"):
    """A started code_task whose worker never wrote a record."""
    rec = approved(home, objective, task_id=task_id)
    saved = {**rec, "status": status, "started_at": time.time(), "error": "worker lost"}
    home.store.put("proposals", rec["id"], saved)
    assert home.store.get("worker_runs", key(task_id)) is None
    return saved


@pytest.mark.parametrize("status", ["needs_reconciliation", "executing"])
def test_abandon_settles_a_proposal_without_a_worker_record(home, repo, steps, status):
    first = orphan(home, status)
    tree = prepare_worktree(home.store, "repo-1", "fix-1")  # the run died after its worktree was made
    (Path(tree["path"]) / "kept.txt").write_text("kept\n")
    view = settle(home.store, first["id"], "abandon")
    assert view["status"] == "failed" and view["worktree_path"] == tree["path"]
    saved = home.store.get("proposals", first["id"])
    assert saved["status"] == "failed" and saved["settlement"]["decision"] == "abandon"
    assert "abandoned by the owner in the terminal" in saved["error"].lower()
    assert "no worker run was recorded" in saved["error"]
    assert home.store.get("worker_runs", key()) is None  # no record is invented
    assert (Path(tree["path"]) / "kept.txt").read_text() == "kept\n" and home.store.get("worktrees", key())
    # The task ID is free again: a new code_task on it runs.
    steps["finish"] = True
    second = execute(home, approved(home, "Alpha first step"))
    assert second["status"] == "completed", second.get("error")
    assert home.store.get("worker_runs", key())["status"] == "completed"


def test_abandon_without_a_record_is_not_repeatable_or_blind(home, repo, steps):
    first = orphan(home)
    settle(home.store, first["id"], "abandon")
    with pytest.raises(Blocked, match="Only an executing or needs_reconciliation"):
        settle(home.store, first["id"], "abandon")
    pending = approved(home, "Other", task_id="fix-2")  # never started
    with pytest.raises(Blocked, match="Only an executing or needs_reconciliation"):
        settle(home.store, pending["id"], "abandon")
    forged = orphan(home, task_id="fix-3")
    home.store.put("proposals", forged["id"], {**forged, "session": "forged"})
    with pytest.raises(Blocked, match="changed"):
        settle(home.store, forged["id"], "abandon")


def test_accept_without_a_record_is_refused(home, repo, steps):
    first = orphan(home)
    with pytest.raises(Blocked, match="nothing to accept"):
        settle(home.store, first["id"], "accept")
    assert home.store.get("proposals", first["id"])["status"] == "needs_reconciliation"
    assert home.store.get("worker_runs", key()) is None


def test_cli_abandon_without_a_record_after_y(home, repo, steps, monkeypatch, capsys):
    first = orphan(home)
    code, asked = run_cli(monkeypatch, home, "abandon", first["id"], tty=True, answer="y")
    shown = capsys.readouterr().out
    assert code == 0 and "[y/N]" in asked[0] and "No worker record" in shown
    assert home.store.get("proposals", first["id"])["status"] == "failed"


@pytest.mark.parametrize("tty,answer", [(False, "y"), (True, ""), (True, "n"), (True, "maybe"), (True, EOFError())])
def test_cli_abandon_without_a_record_changes_nothing_unless_y_in_a_terminal(
        home, repo, steps, monkeypatch, capsys, tty, answer):
    first = orphan(home)
    code, asked = run_cli(monkeypatch, home, "abandon", first["id"], tty=tty, answer=answer)
    assert code == 1 and len(asked) == (1 if tty else 0)
    assert home.store.get("proposals", first["id"]) == first


def test_cli_accept_without_a_record_is_refused_even_after_y(home, repo, steps, monkeypatch, capsys):
    first = orphan(home)
    code, asked = run_cli(monkeypatch, home, "accept", first["id"], tty=True, answer="y")
    assert code == 1 and asked == []  # refused before asking: nothing to accept
    assert "nothing to accept" in capsys.readouterr().err
    assert home.store.get("proposals", first["id"]) == first
