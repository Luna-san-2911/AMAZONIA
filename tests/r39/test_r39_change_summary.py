"""F3.4 round 2: a code_task result says what the run actually changed.

The logged failures: diff_stat was '' for new files, replies claimed fixes that were not
made and requested tests were dropped without a word. Offline: real Git, scripted worker.
"""
from __future__ import annotations

import json

from amazonia import change_summary, project_worker as worker
from amazonia.git_worktrees import git
from r38.conftest import binary  # noqa: F401 - placeholder Egin binary fixture
from r39.test_r39_continuation import key, repo, run, scripted  # noqa: F401 - fixtures

NOTE = "no test file changed"


def files(result):
    return {row["path"]: row for row in result["changes"]["files"]}


def test_new_untracked_file_is_in_diff_stat(home, repo, scripted):
    result = run(home, "Alpha first step")
    assert "alpha.txt" in result["diff_stat"] and "untracked" in result["diff_stat"]
    assert files(result)["alpha.txt"] == {"path": "alpha.txt", "status": "added", "added": 1, "removed": 0}
    assert git(worker.Path(result["worktree"]["path"]), "diff", "--cached", "--name-only") == ""


def test_tracked_and_ignored_files(home, repo, scripted):
    (repo / ".gitignore").write_text("*.log\n")
    git(repo, "add", ".gitignore")
    git(repo, "-c", "user.name=fixture", "-c", "user.email=fixture@example.invalid", "commit", "-qm", "ignore")
    scripted[1]["extra"] = {"README.md": "fixture\nmore\n", "debug.log": "noise\n"}
    result = run(home, "Alpha first step")
    assert files(result)["README.md"] == {"path": "README.md", "status": "modified", "added": 1, "removed": 0}
    assert "README.md" in result["diff_stat"]
    assert "debug.log" not in json.dumps([result["changes"], result["diff_stat"]])


def test_function_and_class_names_without_executing(home, repo, scripted):
    scripted[1]["extra"] = {"mod.py": "raise SystemExit('never run')\n\n\ndef keep():\n    return 1\n\n\n"
                                      "def edit():\n    return 1\n\n\ndef drop():\n    pass\n\n\n"
                                      "class Box:\n    def size(self):\n        return 1\n"}
    first = run(home, "Alpha first step")
    assert files(first)["mod.py"]["defs_added"] == ["Box", "Box.size", "drop", "edit", "keep"]
    scripted[1]["extra"] = {"mod.py": "raise SystemExit('never run')\n\n\ndef keep():\n    return 1\n\n\n"
                                      "def edit():\n    return 2\n\n\n"
                                      "class Box:\n    def size(self):\n        return 2\n\n"
                                      "async def fresh():\n    pass\n"}
    second = run(home, "Beta builds on alpha")
    row = files(second)["mod.py"]
    assert row["defs_added"] == ["fresh"] and row["defs_changed"] == ["Box.size", "edit"]
    assert row["defs_removed"] == ["drop"]
    # Only this run's changes: the earlier run's other file is not listed as changed again.
    assert set(files(second)) == {"mod.py", "beta.txt"} and second["changes"]["scope"] == "this run"
    assert "alpha.txt" in second["diff_stat"]  # diff_stat stays cumulative since the base


def test_python_that_does_not_parse_is_reported(home, repo, scripted):
    scripted[1]["extra"] = {"bad.py": "def f():\\n    pass\n"}
    assert "line 1" in files(run(home, "Alpha first step"))["bad.py"]["syntax_error"]


def test_missing_tests_are_said(home, repo, scripted):
    result = run(home, "Alpha adds the helper; write tests for it")
    assert any(NOTE in note for note in result["notes"])


def test_missing_tests_note_not_triggered(home, repo, scripted):
    scripted[1]["extra"] = {"tests/test_alpha.py": "def test_alpha():\n    pass\n"}
    assert not any(NOTE in n for n in run(home, "Alpha add tests")["notes"])
    scripted[1]["extra"] = {}
    # No tests asked: running tests, a refusal, and words only in appended guidance do not count.
    for task, objective in enumerate((
            "Beta changes the helper, then run the tests", "Gamma fixes it. Do not add tests.",
            "Delta rename\n\nSelected guidance (advisory, not authorization):\nAlways add tests.")):
        assert not any(NOTE in n for n in run(home, objective, task_id=f"t-{task}")["notes"]), objective


def test_requested_wording():
    for text in ("add a test", "write unit tests", "Append test_apply_grants and test_add_root",
                 "Tests: round trip", "add the function with tests", "The tests to be appended are"):
        assert change_summary.tests_requested(text), text
    for text in ("run the tests", "inspect test_worktree output", "you cannot run tests",
                 "do not write tests", "rename latest"):
        assert not change_summary.tests_requested(text), text


def test_preflight_tests_count_as_a_request(home, repo, scripted):
    run(home, "Alpha first step")
    work = home.store.get("worktrees", key())
    cursor = {}
    change_summary.begin(home.store, work, cursor, "Tidy up", [["python", "-m", "pytest"]])
    assert any(NOTE in n for n in change_summary.report(home.store, work, cursor)["notes"])


def test_nothing_changed_is_said(home, repo, scripted):
    run(home, "Alpha first step")
    work, cursor = home.store.get("worktrees", key()), {"run": 1}
    change_summary.begin(home.store, work, cursor, "Fix the bug", [])
    report = change_summary.report(home.store, work, cursor)
    assert report["changes"]["files"] == [] and any("No file changed" in n for n in report["notes"])


def test_record_without_a_start_snapshot_reports_since_base(home, repo, scripted):
    """A run begun by an earlier release has no start file: resumed, it still reports."""
    run(home, "Alpha first step")
    report = change_summary.report(home.store, home.store.get("worktrees", key()), {"run": 7})
    assert report["changes"]["scope"] == "since the worktree base"
    assert [row["path"] for row in report["changes"]["files"]] == ["alpha.txt"]


def test_result_is_bounded(home, repo, scripted):
    body = "".join(f"def function_with_a_long_name_{n:03}():\n    pass\n" for n in range(100))
    scripted[1]["extra"] = {f"pkg/module_with_a_long_name_{n:02}.py": body for n in range(60)}
    result = run(home, "Alpha first step")
    changes = result["changes"]
    assert changes["files_total"] == 61 and changes["truncated"]
    assert len(changes["files"]) <= change_summary.MAX_FILES
    assert all(len(row.get("defs_added", [])) <= change_summary.MAX_NAMES for row in changes["files"])
    assert len(json.dumps(changes)) <= change_summary.MAX_CHARS
    assert len(result["diff_stat"]) <= change_summary.MAX_STAT and "truncated" in result["diff_stat"]


def test_a_failing_summary_never_fails_the_run(home, repo, scripted, monkeypatch):
    def broken(*args):
        raise OSError("boom")

    monkeypatch.setattr(change_summary, "_report", broken)
    result = run(home, "Alpha first step")
    assert home.store.get("worker_runs", key())["status"] == "completed"
    assert "unavailable" in result["changes"] and result["diff_stat"] == ""


def test_large_committed_file_does_not_lose_the_summary(home, repo, scripted):
    (repo / "big.txt").write_text("row\n" * 700_000)
    git(repo, "add", "big.txt")
    git(repo, "-c", "user.name=fixture", "-c", "user.email=fixture@example.invalid", "commit", "-qm", "big")
    result = run(home, "Alpha first step")
    work = result["worktree"]
    (worker.Path(work["path"]) / "big.txt").write_text("changed\n")
    changes = change_summary.report(home.store, work, {"run": 9})["changes"]
    row = next(row for row in changes["files"] if row["path"] == "big.txt")
    assert row["status"] == "modified" and "not counted" in row["lines"]


def test_large_files_are_sized_without_being_read(home, repo, scripted, monkeypatch):
    first = run(home, "Alpha first step")
    work = first["worktree"]
    big = worker.Path(work["path"]) / "output.dat"
    big.write_bytes(b"x" * (change_summary._FILE_BYTES + 1))
    real = worker.Path.read_bytes

    def guarded(path):
        assert path.name != "output.dat", "a file over the cap was loaded"
        return real(path)

    monkeypatch.setattr(worker.Path, "read_bytes", guarded)
    cursor = {"run": 1}
    change_summary.begin(home.store, work, cursor, "Tidy up", [])
    unchanged = change_summary.report(home.store, work, cursor)
    assert [row["path"] for row in unchanged["changes"]["files"]] == []
    assert "output.dat | binary, link or large" in unchanged["diff_stat"]
    with big.open("ab") as handle:
        handle.write(b"more")
    [row] = change_summary.report(home.store, work, cursor)["changes"]["files"]
    assert row["path"] == "output.dat" and "not counted" in row["lines"]
