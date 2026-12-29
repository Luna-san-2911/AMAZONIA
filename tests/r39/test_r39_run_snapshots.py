from amazonia import project_worker as worker
from amazonia.git_worktrees import git
from amazonia.storage import Blocked
import pytest
from r38.conftest import binary  # noqa: F401
from r39.test_r39_continuation import key, repo, run, scripted  # noqa: F401

# Tests (the home fixture comes from conftest):
def test_each_completed_run_is_snapshotted(home, repo, scripted):
    first = run(home, "Alpha first step")
    assert first["snapshot_runs"] == [0]
    second = run(home, "Beta builds on alpha")
    assert second["snapshot_runs"] == [0, 1]
    root = first["worktree"]["path"]
    assert git(root, "show", "refs/amazonia/" + key() + "/r0:alpha.txt") == "Alpha first step"
    assert "beta.txt" not in git(root, "ls-tree", "-r", "--name-only", "refs/amazonia/" + key() + "/r0")
    assert git(root, "show", "refs/amazonia/" + key() + "/r1:beta.txt") == "Beta builds on alpha"

def test_snapshot_never_moves_head_or_stages(home, repo, scripted):
    result = run(home, "Alpha first step")
    root = result["worktree"]["path"]
    assert git(root, "rev-parse", "HEAD") == result["worktree"]["base"]
    assert git(root, "diff", "--cached", "--name-only") == ""
    assert git(root, "symbolic-ref", "--short", "HEAD") == "amazonia/" + key()

def test_a_failed_run_is_snapshotted_too(home, repo, scripted, monkeypatch):
    def broken(*args, **kwargs):
        raise Blocked("Worker time budget exhausted")
    monkeypatch.setattr(worker, "capture_turn", broken)
    with pytest.raises(Blocked):
        run(home, "Alpha first step")
    record = home.store.get("worktrees", key())
    assert git(record["path"], "show", "refs/amazonia/" + key() + "/r0:alpha.txt") == "Alpha first step"
