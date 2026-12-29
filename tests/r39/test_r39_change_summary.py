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
    # The edit guard refuses to break a parsing file, so only a file broken at the base stays broken.
    (repo / "bad.py").write_text("def f(:\n    pass\n")
    git(repo, "add", "bad.py")
    git(repo, "-c", "user.name=fixture", "-c", "user.email=fixture@example.invalid", "commit", "-q", "-m", "bad")
    scripted[1]["extra"] = {"bad.py": "def f(:\n    return 1\n"}
    assert "line 1" in files(run(home, "Alpha first step"))["bad.py"]["syntax_error"]


def facts(result):
    """The test facts as the chat model reads them: structured, and as plain sentences."""
    return result["tests"], [n for n in result["notes"] if n.startswith(("test files", "approved tests"))]


def test_a_run_that_adds_a_test_file_reports_one(home, repo, scripted):
    scripted[1]["extra"] = {"tests/test_a.py": "def test_a():\n    pass\n"}
    tests, lines = facts(run(home, "Alpha adds the helper"))
    assert tests["test_files_changed"] == 1 and tests["new"] == ["tests/test_a.py"] and tests["modified"] == []
    assert lines[0].startswith("test files changed: 1 (tests/test_a.py)")


def test_zero_test_files_is_said_for_any_language(home, repo, scripted):
    """No language guess: the same plain fact whatever the objective says (or negates)."""
    for task, objective in enumerate((
            "Alpha adds the helper; write tests for it", "Beta ajoute des tests unitaires pour la fonction",
            "Gamma schreibe Tests fuer die Funktion", "Delta escribe pruebas para el modulo",
            "Epsilon fixes it. Do not add tests.", "Zeta changes it, then run the tests", "Eta 添加测试")):
        result = run(home, objective, task_id=f"t-{task}")
        tests, lines = facts(result)
        assert tests["test_files_changed"] == 0, objective
        assert lines[0].startswith("test files changed: 0 ("), objective
        assert not any("asked" in n or "requested" in n for n in result["notes"]), objective
    assert "tests_requested" not in dir(change_summary)


def test_modified_and_new_test_files_are_listed_separately(home, repo, scripted):
    scripted[1]["extra"] = {"tests/test_a.py": "def test_a():\n    pass\n", "src/mod.py": "x = 1\n"}
    run(home, "Alpha first step")
    scripted[1]["extra"] = {"tests/test_a.py": "def test_a():\n    assert 1\n", "tests/test_b.py": "pass\n",
                            "src/mod.py": "x = 2\n"}
    tests, lines = facts(run(home, "Beta second step"))
    assert tests["new"] == ["tests/test_b.py"] and tests["modified"] == ["tests/test_a.py"]
    assert tests["test_files_changed"] == 2 and "src/mod.py" not in json.dumps(tests)


def test_approved_tests_are_listed(home, repo, scripted):
    run(home, "Alpha first step")
    work, cursor = home.store.get("worktrees", key()), {"run": 1}
    change_summary.begin(home.store, work, cursor, "Tidy up", [["python", "-m", "pytest", "tests/test_x.py"]])
    tests, lines = facts(change_summary.report(home.store, work, cursor))
    assert tests["approved"] == ["python -m pytest tests/test_x.py"]
    assert lines[1] == "approved tests: python -m pytest tests/test_x.py"
    cursor = {"run": 2}
    change_summary.begin(home.store, work, cursor, "Tidy up", [])
    tests, lines = facts(change_summary.report(home.store, work, cursor))
    assert tests["approved"] == [] and lines[1] == "approved tests: none"


def test_test_facts_are_bounded(home, repo, scripted):
    scripted[1]["extra"] = {f"tests/test_{'x' * 150}_{n:02}.py": "pass\n" for n in range(40)}
    scripted[1]["extra"]["src/m.py"] = "pass\n"
    result = run(home, "Alpha first step")
    work, cursor = result["worktree"], {"run": 1}
    change_summary.begin(home.store, work, cursor, "Tidy up", [["pytest", f"t{n}" * 100] for n in range(9)])
    for shown in (result, change_summary.report(home.store, work, {"run": 0})):
        tests, lines = facts(shown)
        assert tests["test_files_changed"] == 40
        assert len(tests["new"]) <= change_summary.MAX_NAMES and len(lines[0]) <= 3000
        assert lines[0].count("test_xxx") <= change_summary.MAX_NAMES and ", ...)" in lines[0]
    tests, lines = facts(change_summary.report(home.store, work, cursor))
    assert len(tests["approved"]) == change_summary.MAX_TESTS and "4 more" in lines[1]
    assert all(len(command) <= 200 for command in tests["approved"])
    assert len(json.dumps([tests, lines])) < change_summary.MAX_CHARS


def test_record_from_the_previous_release_still_loads(home, repo, scripted):
    """Stored runs carry `asked_tests` and an old note; a cursor without `approved_tests` still reports."""
    run(home, "Alpha first step")
    work = home.store.get("worktrees", key())
    old = {"run": 0, "asked_tests": True}
    report = change_summary.report(home.store, work, old)
    tests, lines = facts(report)
    assert tests["approved"] is None and lines[1] == "approved tests: not recorded"
    assert tests["test_files_changed"] == 0 and not any("asked" in n for n in report["notes"])
    record = home.store.get("worker_runs", key())
    record["result"]["notes"] = ["Tests were asked for, but no test file changed (this run)."]
    home.store.put("worker_runs", key(), record)
    assert home.store.get("worker_runs", key())["result"]["notes"][0].startswith("Tests were asked")


def test_deleted_test_file_is_not_counted_as_changed(home, repo, scripted):
    scripted[1]["extra"] = {"tests/test_a.py": "pass\n"}
    run(home, "Alpha first step")
    work, cursor = home.store.get("worktrees", key()), {"run": 1}
    change_summary.begin(home.store, work, cursor, "Tidy up", [])
    (worker.Path(work["path"]) / "tests" / "test_a.py").unlink()
    tests, lines = facts(change_summary.report(home.store, work, cursor))
    assert tests["test_files_changed"] == 0 and tests["deleted"] == 1 and "test files deleted: 1" in lines[0]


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
