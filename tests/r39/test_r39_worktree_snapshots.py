import os
import subprocess
import pytest
from pathlib import Path

from amazonia import worktree_snapshots as ws
from amazonia.worktree_snapshots import Blocked, ref, restore, runs, take, take_quietly


@pytest.fixture
def worktree(tmp_path):
    # Create a real repo
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "t"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "t@example.invalid"], cwd=repo, check=True)
    # Initial commit
    (repo / "a.txt").write_text("original\n")
    subprocess.run(["git", "add", "a.txt"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-m", "initial"], cwd=repo, check=True)
    # Linked worktree
    wt = tmp_path / "wt"
    subprocess.run(["git", "worktree", "add", "-q", "-b", "side", str(wt)], cwd=repo, check=True)
    yield str(wt)
    # Cleanup: remove the worktree and the repo
    subprocess.run(["git", "worktree", "remove", "-f", str(wt)], cwd=repo, check=False)
    # Note: the repo directory will be removed by tmp_path cleanup


def test_take_records_tracked_changes_and_untracked_files(worktree):
    # Modify tracked file and add an untracked file
    a_txt = Path(worktree) / "a.txt"
    a_txt.write_text("modified\n")
    (Path(worktree) / "new.txt").write_text("new\n")
    # Take snapshot
    commit = take(worktree, "w-1", 0)
    assert commit
    # Check the snapshot contains the modified and new files
    # We'll use git show to get the contents at the commit
    show_a = subprocess.run(
        ["git", "show", f"{commit}:a.txt"],
        cwd=worktree,
        capture_output=True,
        text=True,
        check=True,
    )
    assert show_a.stdout == "modified\n"
    show_new = subprocess.run(
        ["git", "show", f"{commit}:new.txt"],
        cwd=worktree,
        capture_output=True,
        text=True,
        check=True,
    )
    assert show_new.stdout == "new\n"


def test_take_never_moves_head_or_the_index(worktree):
    # Record initial state
    head_before = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=worktree,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    status_before = subprocess.run(
        ["git", "status", "--porcelain"],
        cwd=worktree,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    branch_before = subprocess.run(
        ["git", "rev-parse", "--abbrev-ref", "HEAD"],
        cwd=worktree,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    # Take snapshot
    take(worktree, "w-1", 0)
    # After take
    head_after = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=worktree,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    status_after = subprocess.run(
        ["git", "status", "--porcelain"],
        cwd=worktree,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    branch_after = subprocess.run(
        ["git", "rev-parse", "--abbrev-ref", "HEAD"],
        cwd=worktree,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    assert head_before == head_after
    assert status_before == status_after
    assert branch_before == branch_after


def test_ignored_and_large_files_are_skipped(worktree, monkeypatch):
    # Commit a .gitignore that ignores *.log
    (Path(worktree) / ".gitignore").write_text("*.log\n")
    subprocess.run(["git", "add", ".gitignore"], cwd=worktree, check=True)
    subprocess.run(["git", "commit", "-m", "add gitignore"], cwd=worktree, check=True)
    # Create a .log file and a large file
    (Path(worktree) / "a.log").write_text("ignored\n")
    large_size = 6_000_000  # larger than MAX_FILE (5_000_000)
    (Path(worktree) / "large.bin").write_bytes(b"x" * large_size)
    # Monkeypatch MAX_FILE to be smaller to ensure the large file is skipped
    # Actually, we want to test that the large file is skipped because it's > MAX_FILE.
    # We'll set MAX_FILE to 1000 in the module for this test.
    monkeypatch.setattr(ws, "MAX_FILE", 1000)
    # Take snapshot
    take(worktree, "w-1", 0)
    # List files in the snapshot tree
    # We need to get the commit ref for the snapshot
    commit_ref = ref("w-1", 0)
    # Get the list of files in the snapshot
    ls_tree = subprocess.run(
        ["git", "ls-tree", "-r", "--name-only", commit_ref],
        cwd=worktree,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    files = set(ls_tree.split()) if ls_tree else set()
    # a.log and large.bin should not be in the snapshot
    assert "a.log" not in files
    assert "large.bin" not in files
    # But a.txt and .gitignore should be
    assert "a.txt" in files
    assert ".gitignore" in files


def test_runs_lists_numbers(worktree):
    # Initially no snapshots
    assert runs(worktree, "w-1") == []
    # Take snapshot for run 0 and 2
    take(worktree, "w-1", 0)
    take(worktree, "w-1", 2)
    assert runs(worktree, "w-1") == [0, 2]
    # Another worktree ID should have no snapshots
    assert runs(worktree, "w-2") == []


def test_restore_brings_back_one_file(worktree):
    # Take snapshot at run 0
    take(worktree, "w-1", 0)
    # Change a.txt
    a_txt = Path(worktree) / "a.txt"
    a_txt.write_text("changed\n")
    # Restore a.txt from snapshot
    restore(worktree, "w-1", 0, "a.txt")
    # Check the content is back to original
    assert a_txt.read_text() == "original\n"
    # The index should not be changed (i.e., no diff --cached)
    diff_index = subprocess.run(
        ["git", "diff", "--cached"],
        cwd=worktree,
        capture_output=True,
        text=True,
    )
    assert diff_index.stdout == "" and diff_index.stderr == "" and diff_index.returncode == 0


def test_restore_unknown_run_is_refused(worktree):
    with pytest.raises(Blocked) as excinfo:
        restore(worktree, "w-1", 99, "a.txt")
    assert "No snapshot r99 for this worktree" in str(excinfo.value)


def test_take_quietly_returns_none_outside_a_repo(tmp_path):
    # A plain directory (not a git repo)
    plain = tmp_path / "plain"
    plain.mkdir()
    assert take_quietly(str(plain), "w-1", 0) is None
