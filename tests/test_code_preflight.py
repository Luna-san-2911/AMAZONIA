"""Approved preflight, isolated execution and bounded Egin repairs."""
import os
from pathlib import Path
import shutil
import sys

import pytest
from amazonia.code import git, register_project, validate_preflight
from amazonia import project_worker as worker
from amazonia.process import Result, run as run_process
from amazonia.storage import Blocked, Store, read_json

def test_preflight_validation():
    assert validate_preflight([["python", "-m", "pytest", "-q"]]) == [["python", "-m", "pytest", "-q"]]
    assert validate_preflight(None) == []
    for invalid in (["echo"], [[""]], [[123]], [[str("x") + "\0"]], [["python"]] * 13):
        with pytest.raises(ValueError):
            validate_preflight(invalid)



def mock_worker(tmp_path, monkeypatch, codes, *, use_diagnostic=False):
    root = tmp_path / "work"
    root.mkdir()
    monkeypatch.setattr(worker, "prepare_worktree", lambda *_: {"id": "w-test", "path": str(root)})
    monkeypatch.setattr(worker, "verified_binary", lambda *_: (Path("egin"), "a"*64))
    monkeypatch.setattr(worker, "git", lambda *a, **k: "clean")
    monkeypatch.setattr(worker, "test_runtime_available", lambda *_: True)
    calls = []
    class FakeSession:
        def __init__(self, store, session, selection, instructions, functions):
            tools = {f.__name__: f for f in functions}
            self.check = tools.pop("check_approved_tests", None)
            self.write = tools["write_code"]
            assert set(tools) == {"list_code", "read_code", "write_code", "list_code_page", "read_code_range",
                                  "search_code", "inspect_git", "inspect_artifact", "edit_code", "move_code", "remove_code",
                                  "repository_context", "apply_patch", "rollback_change"}
        def turn(self, prompt, *, timeout, max_steps=30):
            calls.append(("turn", prompt, timeout))
            if use_diagnostic:
                assert self.check is not None
                assert self.check()["status"] == "diagnostic"
                self.write("src/parser.py", "# Updated after reading the diagnostic\n")
                assert self.check()["status"] == "reserved_for_final_verification"
            return {"text": "code ready", "turn_events": [], "stats": {}}
    monkeypatch.setattr(worker, "EginSession", FakeSession)
    codes = iter(codes)
    def test(store, worktree, argv, *, timeout):
        calls.append(("test", argv, timeout))
        code = next(codes)
        if code is None:
            raise Blocked("sandbox unavailable")
        return Result(code, "output", "SyntaxError" if code else "")
    monkeypatch.setattr(worker, "approved_test", test)
    return Store(tmp_path / "state"), calls

def run(store, tests, **kwargs):
    opts = dict(project="repo", task_id="task", objective="Fix parser", write=True,
                model="ollama-local:test", timeout=300, preflight_timeout=60,
                max_preflight_repairs=0, preflight_tests=tests)
    return worker.run_worker(store, **(opts | kwargs))

def test_passed_preflight_is_independently_run(tmp_path, monkeypatch):
    store, calls = mock_worker(tmp_path, monkeypatch, [0, 0])
    tests = [["python", "-m", "compileall", "-q", "."], ["python", "-m", "pytest", "-q"]]
    result = run(store, tests)
    assert result["preflight"]["passed"] is True
    assert calls[0][0] == "turn" and 0 < calls[0][2] <= 240
    assert [c[1] for c in calls[1:]] == tests
    assert Path(result["preflight"]["evidence"]).is_file()
    assert result["scientifically_validated"] is False
    assert run(store, tests) == result
    assert len(calls) == 3

def test_worker_cannot_modify_approved_verification_inputs(tmp_path, monkeypatch):
    store, _ = mock_worker(tmp_path, monkeypatch, [0, 0, 0])
    work = tmp_path / "work"
    (work / "fixtures").mkdir()
    (work / "fixtures" / "case.json").write_text("{}")
    (work / "verify.py").write_text("print('approved check')")
    (work / "check.sh").write_text("exit 0\n")
    (work / "custom_check.py").write_text("def check(): pass\n")

    class Session:
        def __init__(self, store, session, selection, instructions, functions):
            self.write = next(f for f in functions if f.__name__ == "write_code")

        def turn(self, prompt, *, timeout):
            for path in ("fixtures/case.json", "verify.py", "tests/test_new.py", "pyproject.toml",
                         "check.sh", "custom_check.py"):
                with pytest.raises(Blocked, match="protected verification input"):
                    self.write(path, "replacement")
            self.write("src/code.py", "print('new code')")
            return {"text": "ready", "turn_events": [], "stats": {}}

    monkeypatch.setattr(worker, "EginSession", Session)
    result = run(store, [["python", "verify.py"], ["./check.sh"],
                         ["pytest", "custom_check.py::check"]], verification_paths=["fixtures"])
    assert result["preflight"]["passed"] and len(result["preflight"]["verification_sha256"]) == 64
    assert (work / "fixtures" / "case.json").read_text() == "{}"


def test_failed_preflight_preserves_evidence_and_blocks_completion(tmp_path, monkeypatch):
    store, calls = mock_worker(tmp_path, monkeypatch, [1])
    with pytest.raises(Blocked, match="preflight failed"):
        run(store, [["python", "-m", "pytest"]])
    assert len(calls) == 2
    assert list((store.root / "code_runs" / "w-test").glob("preflight-*.json"))
    assert store.get("worker_runs", "w-test")["status"] == "unresolved"

def test_preflight_cannot_exceed_approved_total(tmp_path, monkeypatch):
    store, calls = mock_worker(tmp_path, monkeypatch, [])
    with pytest.raises(ValueError, match="Reserve"):
        run(store, [["python", "--version"]], timeout=180, preflight_timeout=180)
    assert not calls

def test_action_rejects_unbounded_tests(tmp_path):
    from amazonia.home import Home
    from amazonia.actions import Actions
    home = Home(tmp_path / "state", tmp_path / "vault")
    act = Actions(home)
    base = {"project": "project", "task_id": "test", "objective": "Fix code"}
    with pytest.raises(ValueError):
        act.propose("code_task", {**base, "preflight_tests": [["python"]] * 13}, "s")
    with pytest.raises(ValueError):
        act.propose("code_task", {**base, "preflight_tests": [["python"]],
                                  "preflight_timeout": 180, "timeout": 200}, "s")
    proposed = act.propose("code_task", {**base,
                           "preflight_tests": [["python", "-m", "pytest", "-q"]],
                           "preflight_timeout": 60, "timeout": 300}, "s")
    assert proposed["status"] == "pending"
    with pytest.raises(ValueError, match="reasoning"):
        act.propose("code_task", {**base, "timeout": 80, "exploration_seconds": 75}, "s")
    with pytest.raises(ValueError, match="sandbox budget"):
        act.propose("code_task", {**base, "exploration_seconds": True}, "s")
    bounded = act.propose("code_task", {**base, "exploration_seconds": 30}, "s")
    assert bounded["parameters"]["exploration_seconds"] == 30
    regression = {**base, "write": True, "preflight_tests": [["python", "verify.py"]]}
    for invalid in ({"test": True, "exit_code": 1}, {"test": 2, "exit_code": 1},
                    {"test": 1, "exit_code": 0}, {"test": 1, "exit_code": 127}):
        with pytest.raises(ValueError, match="Reproduction"):
            act.propose("code_task", {**regression, "reproduction_test": invalid}, "s")
    with pytest.raises(ValueError, match="edit"):
        act.propose("code_task", {**regression, "write": False,
                                 "reproduction_test": {"test": 1, "exit_code": 1}}, "s")


def test_experiment_is_optional_bounded_and_final_test_still_runs(tmp_path, monkeypatch):
    store, calls = mock_worker(tmp_path, monkeypatch, [0])
    monkeypatch.setattr(worker, "exploration_endpoint", lambda *_: "unix:///fixture.sock")
    commands = []

    def sandbox(store, root, argv, *, timeout, limit, endpoint):
        assert endpoint == "unix:///fixture.sock"
        assert 0 < timeout <= 30 and limit == 256_000
        commands.append(argv)
        return Result(1, "diagnostic output", "synthetic failure")

    class Session:
        def __init__(self, store, session, selection, instructions, functions):
            self.experiment = next(f for f in functions if f.__name__ == "run_experiment")

        def turn(self, prompt, *, timeout):
            for _ in range(8):
                result = self.experiment(["python", "-m", "compileall", "src"])
                assert result["status"] == "exploratory" and result["exit_code"] == 1
            assert self.experiment(["python", "--version"])["status"] == "exploration_budget_exhausted"
            return {"text": "ready", "turn_events": [], "stats": {}}

    monkeypatch.setattr(worker, "EginSession", Session)
    monkeypatch.setattr(worker, "offline_test", sandbox)
    result = run(store, [["python", "-m", "pytest"]], exploration_seconds=30)
    assert len(commands) == 8
    assert len(list((store.root / "code_runs" / "w-test").glob("experiment-*.json"))) == 8
    assert [entry[0] for entry in calls] == ["test"]
    assert result["preflight"]["passed"]



def test_egin_fixes_failed_preflight_without_new_approval(tmp_path, monkeypatch):
    store, calls = mock_worker(tmp_path, monkeypatch, [1, 0])
    result = run(store, [["python", "-m", "pytest"]], max_preflight_repairs=1)
    assert result["preflight"]["passed"] is True
    assert result["preflight"]["repair_round"] == 1
    assert [c[0] for c in calls] == ["turn", "test", "turn", "test"]
    assert "SyntaxError" in calls[2][1]
    assert len(list((store.root / "code_runs" / "w-test").glob("preflight-*.json"))) == 2
    assert len(list((store.root / "code_runs" / "w-test").glob("turn-*.json"))) == 2


@pytest.mark.parametrize(("codes", "passes"), [([1, 0], True), ([0, 1], False)])
def test_early_diagnostics_use_one_approved_round_and_require_final_tests(
        tmp_path, monkeypatch, codes, passes):
    store, calls = mock_worker(tmp_path, monkeypatch, codes, use_diagnostic=True)
    tests = [["python", "-m", "pytest"]]
    if passes:
        result = run(store, tests, max_preflight_repairs=1)
        assert result["preflight"]["passed"]
    else:
        with pytest.raises(Blocked, match="bounded repair attempts"):
            run(store, tests, max_preflight_repairs=1)
    evidence = store.root / "code_runs" / "w-test"
    assert len(list(evidence.glob("diagnostic-*.json"))) == 1
    assert len(list(evidence.glob("preflight-*.json"))) == 1
    assert [c[0] for c in calls] == ["turn", "test", "test"]
    assert sum(entry[2] for entry in calls if entry[0] == "test") <= 60


def test_native_egin_diagnoses_edits_and_independently_verifies(tmp_path, monkeypatch, mock_provider):
    from amazonia import egin_runtime

    native_state = os.environ.get("AMAZONIA_EGIN_TEST_STATE")
    if not native_state:
        pytest.skip("Set AMAZONIA_EGIN_TEST_STATE to the installed Egin state directory")
    store, calls = mock_worker(tmp_path, monkeypatch, [1, 0])
    store.put("runtime", "egin", Store(Path(native_state)).get("runtime", "egin"))
    monkeypatch.setattr(worker, "EginSession", egin_runtime.EginSession)
    monkeypatch.setattr(egin_runtime, "LOCAL_URL", mock_provider.url)
    parser = tmp_path / "work" / "src" / "parser.py"
    parser.parent.mkdir()
    parser.write_text("# Original parser\n", encoding="utf-8")
    mock_provider.replies.extend([
        ("amazonia__search_code", {"query": "Original parser"}),
        ("amazonia__read_code_range", {"path": "src/parser.py", "start_line": 1, "limit": 1}),
        ("amazonia__check_approved_tests", {}),
        ("amazonia__edit_code", {"path": "src/parser.py", "old": "Original parser", "new": "Repaired parser"}),
        "Parser ready for independent verification.",
    ])
    result = run(store, [["python", "-m", "pytest"]], max_preflight_repairs=1)
    assert [entry[0] for entry in calls] == ["test", "test"]
    assert "SyntaxError" in str(mock_provider.requests[3]["messages"])
    assert parser.read_text() == "# Repaired parser\n"
    assert result["preflight"]["passed"]


@pytest.fixture
def regression_project(tmp_path, monkeypatch):
    from amazonia import managed_code
    from amazonia.home import Home

    repo = tmp_path / "repo"
    repo.mkdir()
    initial = "def clamp(value):\n    return value\n"
    (repo / "percentage.py").write_text(initial, encoding="utf-8")
    (repo / ".gitignore").write_text("local-result.txt\n", encoding="utf-8")
    verifier = ("from runpy import run_path\n"
                "clamp = run_path('percentage.py')['clamp']\n"
                "assert clamp(-2) == 0, 'below range must clamp to zero'\n"
                "assert clamp(102) == 100, 'above range must clamp to 100'\n"
                "assert clamp(50) == 50, 'in range must be unchanged'\n")
    (repo / "verify.py").write_text(verifier, encoding="utf-8")
    git(repo, "init")
    git(repo, "add", "--all")
    git(repo, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-m", "Fixture")
    home = Home(tmp_path / "state", tmp_path / "vault")
    register_project(home.store, "repo", str(repo))
    argv = ["python", "-I", "verify.py"]
    calls = []

    def fixture_runtime(store, root, command, *, timeout, limit):
        # Only this synthetic fixture runs here. Production tests require isolation.
        assert command == argv
        snapshot = tmp_path / f"check-{len(calls)}"
        shutil.copytree(root, snapshot, ignore=shutil.ignore_patterns(".git"))
        assert (snapshot / "verify.py").read_text(encoding="utf-8") == verifier
        assert (snapshot / "percentage.py").read_text(encoding="utf-8") in {
            initial, "def clamp(value):\n    return max(0, value)\n",
            "def clamp(value):\n    return min(100, max(0, value))\n",
        }
        result = run_process([sys.executable, *argv[1:]], cwd=snapshot, timeout=timeout, limit=limit)
        calls.append(result)
        return result

    monkeypatch.setattr(worker, "test_runtime_available", lambda *_: True)
    monkeypatch.setattr(managed_code, "offline_test", fixture_runtime)
    monkeypatch.delenv("AMAZONIA_TEST_SANDBOX", raising=False)
    return home, repo, argv, calls


def test_approved_native_coding_loop_reproduces_repairs_and_verifies(regression_project, monkeypatch, mock_provider):
    from amazonia import egin_runtime
    from amazonia.actions import Actions
    from amazonia.presentation import describe

    native_state = os.environ.get("AMAZONIA_EGIN_TEST_STATE")
    if not native_state:
        pytest.skip("Set AMAZONIA_EGIN_TEST_STATE to the installed Egin state directory")
    home, repo, argv, calls = regression_project
    home.store.put("runtime", "egin", Store(Path(native_state)).get("runtime", "egin"))
    monkeypatch.setattr(egin_runtime, "LOCAL_URL", mock_provider.url)
    mock_provider.replies.extend([
        ("amazonia__search_code", {"query": "def clamp"}),
        ("amazonia__read_code_range", {"path": "percentage.py", "start_line": 1, "limit": 2}),
        ("amazonia__edit_code", {"path": "percentage.py", "old": "return value", "new": "return max(0, value)"}),
        "Handled the lower bound.",
        ("amazonia__edit_code", {"path": "percentage.py", "old": "return max(0, value)",
                                 "new": "return min(100, max(0, value))"}),
        "Handled both bounds.",
    ])
    actions = Actions(home)
    proposal = actions.propose("code_task", {"project": "repo", "task_id": "clamp", "write": True,
                               "objective": "Clamp percentages to the range 0 through 100",
                               "model": "ollama-local:test", "preflight_tests": [argv],
                               "reproduction_test": {"test": 1, "exit_code": 1}}, "fixture")
    assert "# Bug reproduction" in proposal["parameters"]["guidance_snapshot"]
    assert not calls and not mock_provider.requests
    assert "must exit 1 before edits" in describe(proposal)

    result = actions.execute(proposal["id"], "fixture", proposal["fingerprint"])
    assert "# Bug reproduction" in str(mock_provider.requests[0]["messages"])
    assert [call.code for call in calls] == [1, 1, 0]
    assert "below range must clamp to zero" in str(mock_provider.requests[0]["messages"])
    assert "above range must clamp to 100" in str(mock_provider.requests[4]["messages"])
    assert result["verification_status"] == "checks_passed"
    baseline = read_json(Path(result["reproduction"]["evidence"]))
    final = read_json(Path(result["preflight"]["evidence"]))
    assert baseline["reproduced"] and final["passed"] and final["repair_round"] == 1
    assert final["reproduction_evidence"] == baseline["evidence"]
    assert baseline["check"]["argv"] == final["checks"][0]["argv"] == argv
    assert baseline["worktree_sha256"] != final["worktree_sha256"]
    assert final["worktree_unchanged_during_tests"] and final["reviewable_change_from_reproduction"]
    assert git(repo, "status", "--porcelain") == ""
    assert "return value" in (repo / "percentage.py").read_text(encoding="utf-8")
    preview = actions.propose("preview_worktree", {"key": result["worktree"]["id"]}, "fixture")
    diff = actions.execute(preview["id"], "fixture", preview["fingerprint"])["diff"]
    assert "+    return min(100, max(0, value))" in diff
    assert len(calls) == 3


def test_unreproduced_regression_stops_before_model_edits(regression_project, monkeypatch):
    home, repo, argv, calls = regression_project
    monkeypatch.setattr(worker, "verified_binary", lambda *_: (Path("egin"), "a" * 64))

    def unexpected_turn(*args, **kwargs):
        pytest.fail("Agent must not start a model turn without confirmed reproduction")

    monkeypatch.setattr(worker.EginSession, "turn", unexpected_turn)
    with pytest.raises(Blocked, match=r"Regression was not reproduced \(exit code 1\)"):
        run(home.store, [argv], reproduction_test={"test": 1, "exit_code": 2})
    record, = home.store.items("worker_runs")
    receipt = read_json(Path(record["reproduction_evidence"]))
    assert record["status"] == "unresolved" and not receipt["reproduced"]
    assert len(calls) == 1 and git(repo, "status", "--porcelain") == ""


@pytest.mark.parametrize("ignored_edit", [False, True])
def test_regression_verification_requires_a_reviewable_edit(regression_project, monkeypatch, ignored_edit):
    home, _, argv, calls = regression_project
    monkeypatch.setattr(worker, "verified_binary", lambda *_: (Path("egin"), "a" * 64))
    def turn(*args, **kwargs):
        if ignored_edit:
            worktree, = home.store.items("worktrees")
            (Path(worktree["path"]) / "local-result.txt").write_text("ignored change", encoding="utf-8")
        return {"text": "Ready", "turn_events": [], "stats": {}}

    monkeypatch.setattr(worker.EginSession, "turn", turn)
    approved = worker.approved_test

    def inconsistent(*args, **kwargs):
        return Result(0, "", "") if calls else approved(*args, **kwargs)

    monkeypatch.setattr(worker, "approved_test", inconsistent)
    with pytest.raises(Blocked, match="passed without a reviewable worktree change"):
        run(home.store, [argv], reproduction_test={"test": 1, "exit_code": 1})
    path, = (home.store.root / "code_runs").glob("*/preflight-*.json")
    receipt = read_json(path)
    assert receipt["checks"][0]["passed"] and not receipt["passed"]
    assert not receipt["reviewable_change_from_reproduction"]


def test_egin_stops_after_approved_repair_limit(tmp_path, monkeypatch):
    store, calls = mock_worker(tmp_path, monkeypatch, [1, 1])
    with pytest.raises(Blocked, match="bounded repair attempts"):
        run(store, [["python", "-m", "pytest"]], max_preflight_repairs=1)
    assert len(calls) == 4

def test_test_infrastructure_failure_does_not_trigger_repair(tmp_path, monkeypatch):
    store, calls = mock_worker(tmp_path, monkeypatch, [None])
    with pytest.raises(Blocked, match="infrastructure"):
        run(store, [["python", "-m", "pytest"]], max_preflight_repairs=1)
    assert len(calls) == 2


def test_completed_worker_refuses_stale_evidence(tmp_path, monkeypatch):
    store, calls = mock_worker(tmp_path, monkeypatch, [0])
    tests = [["python", "-m", "pytest"]]
    result = run(store, tests)
    assert result["preflight"]["worktree_sha256"]
    assert store.items("telemetry_warnings") == []
    assert [e["kind"] for e in store.items("telemetry_events")] == ["code_preflight", "code_task"]
    (tmp_path / "work" / "changed.py").write_text("print(1)")
    with pytest.raises(Blocked, match="stale verification"):
        run(store, tests)
    assert len(calls) == 2


@pytest.mark.parametrize("boundary", ["ready_to_verify", "checking"])
def test_interrupt_replays_neither_edit_nor_uncertain_test(tmp_path, monkeypatch, boundary):
    store, calls = mock_worker(tmp_path, monkeypatch, [0])
    tests = [["python", "-m", "pytest"]]
    put = store.put

    def interrupt(category, key, value):
        put(category, key, value)
        if category == "worker_runs" and value["status"] == boundary:
            raise KeyboardInterrupt

    monkeypatch.setattr(store, "put", interrupt)
    with pytest.raises(KeyboardInterrupt):
        run(store, tests)
    monkeypatch.setattr(store, "put", put)
    if boundary == "checking":
        with pytest.raises(Blocked, match="unresolved"):
            run(store, tests)
        assert [c[0] for c in calls] == ["turn"]
    else:
        assert run(store, tests)["preflight"]["passed"]
        assert [c[0] for c in calls] == ["turn", "test"]


def test_reproduction_requires_matching_failure(regression_project, monkeypatch):
    home, _, argv, calls = regression_project
    monkeypatch.setattr(worker, "verified_binary", lambda *_: (Path("egin"), "a" * 64))
    monkeypatch.setattr(worker.EginSession, "turn", lambda *args, **kwargs: pytest.fail("unexpected edit"))
    with pytest.raises(Blocked, match="not reproduced"):
        run(home.store, [argv], reproduction_test={"test": 1, "exit_code": 1,
                                                 "failure_contains": "a different error"})
    assert len(calls) == 1


def test_source_changed_by_test_cannot_pass(tmp_path, monkeypatch):
    store, _ = mock_worker(tmp_path, monkeypatch, [])

    def mutate(store, root, argv, **kwargs):
        (root / "altered.py").write_text("changed")
        return Result(0, "", "")

    monkeypatch.setattr(worker, "approved_test", mutate)
    with pytest.raises(Blocked, match="changed during independent"):
        run(store, [["python", "-m", "pytest"]])
    assert not store.get("worktree_checks", "w-test")["passed"]


def test_approved_coding_resume_and_stale_publication_gate(regression_project, monkeypatch):
    from amazonia.actions import Actions
    from amazonia.code import check_worktree_evidence, preview_worktree
    from amazonia import managed_code
    home, _, argv, calls = regression_project
    store = home.store
    actions = Actions(home)
    turns = []
    monkeypatch.setattr(worker, "verified_binary", lambda *_: (Path("egin"), "a" * 64))

    def fix(*args, **kwargs):
        turns.append(True)
        work, = store.items("worktrees")
        (Path(work["path"]) / "percentage.py").write_text(
            "def clamp(value):\n    return min(100, max(0, value))\n", encoding="utf-8")
        return {"text": "Ready", "turn_events": [], "stats": {}}

    monkeypatch.setattr(worker.EginSession, "turn", fix)
    proposal = actions.propose("code_task", {
        "project": "repo", "task_id": "resume", "write": True, "objective": "Clamp",
        "model": "ollama-local:test", "preflight_tests": [argv],
        "reproduction_test": {"test": 1, "exit_code": 1, "failure_contains": "below range must clamp"}
    }, "session")
    with pytest.raises(Blocked):
        actions.resume_code(proposal["id"], "session")
    put = store.put

    def interrupt(category, key, row):
        put(category, key, row)
        if category == "worker_runs" and row["status"] == "ready_to_verify":
            raise KeyboardInterrupt

    monkeypatch.setattr(store, "put", interrupt)
    with pytest.raises(KeyboardInterrupt):
        actions.execute(proposal["id"], "session", proposal["fingerprint"])
    monkeypatch.setattr(store, "put", put)
    with pytest.raises(Blocked):
        actions.resume_code(proposal["id"], "other")
    result = actions.resume_code(proposal["id"], "session")
    work = result["worktree"]
    root = Path(work["path"])
    assert [call.code for call in calls] == [1, 0] and len(turns) == 1
    assert check_worktree_evidence(store, work["id"], root) == "checks_passed"
    (root / "other.py").write_text("print(1)")
    assert preview_worktree(store, work["id"])["verification_status"] == "stale_or_unresolved"
    assert actions.receipt(proposal["id"], "session")["result"]["verification_status"] == "stale_or_unresolved"
    from amazonia.code import test_worktree as check
    monkeypatch.setattr(managed_code, "approved_test", lambda *a, **kw: Result(0, "", ""))
    assert check(store, work["id"], ["other"])["passed"]
    with pytest.raises(Blocked, match="stale"):
        check_worktree_evidence(store, work["id"], root)
    assert len(turns) == 1


class InterruptedAfterCheck(BaseException):
    pass


@pytest.mark.parametrize("recovery", ["resume", "stale", "missing", "infrastructure", "exhausted"])
def test_r16_repair_resumes_only_confirmed_failed_check(tmp_path, monkeypatch, recovery):
    code = 125 if recovery == "infrastructure" else 1
    store, calls = mock_worker(tmp_path, monkeypatch, [code, 0])
    tests = [["python", "verify.py"]]
    repairs = 0 if recovery == "exhausted" else 1
    real = worker._repair_prompt

    def interrupt(*args, **kwargs):
        raise InterruptedAfterCheck()

    monkeypatch.setattr(worker, "_repair_prompt", interrupt)
    with pytest.raises(InterruptedAfterCheck):
        run(store, tests, max_preflight_repairs=repairs)
    monkeypatch.setattr(worker, "_repair_prompt", real)
    failed = store.get("worktree_checks", "w-test")
    if recovery == "stale":
        (tmp_path / "work" / "unreviewed.py").write_text("# changed after verification")
    elif recovery == "missing":
        Path(failed["evidence"]).unlink()
    if recovery == "resume":
        result = run(store, tests, max_preflight_repairs=repairs)
        assert result["preflight"]["passed"]
        assert result["preflight"]["repair_round"] == 1
        assert result["preflight"]["attempt"] != failed["attempt"]
        assert [call[0] for call in calls] == ["turn", "test", "turn", "test"]
        assert "independently run approved tests failed" in calls[2][1]
    else:
        with pytest.raises(Blocked, match="preflight failed" if recovery == "exhausted" else "Reconcile"):
            run(store, tests, max_preflight_repairs=repairs)
        assert [call[0] for call in calls] == ["turn", "test"]


@pytest.mark.parametrize("kind", ["feature", "refactor"])
def test_r26_plan_tracks_independent_patch_verification(regression_project, monkeypatch,
                                                       mock_provider, kind):
    from amazonia import egin_runtime
    from amazonia.actions import Actions
    from amazonia.project_plan import plan_view, save_plan

    native_state = os.environ.get("AMAZONIA_EGIN_TEST_STATE")
    if not native_state:
        pytest.skip("Installed Egin required")
    home, repo, argv, calls = regression_project
    initial = "return value"
    if kind == "refactor":
        initial = "return 0 if value < 0 else 100 if value > 100 else value"
        (repo / "percentage.py").write_text(f"def clamp(value):\n    {initial}\n", encoding="utf-8")
        git(repo, "add", "percentage.py")
        git(repo, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
            "commit", "-m", "Seed working baseline")
        baseline = repo.parent / "refactor-baseline"
        shutil.copytree(repo, baseline, ignore=shutil.ignore_patterns(".git"))
        assert run_process([sys.executable, *argv[1:]], cwd=baseline, timeout=10).code == 0
    verifier = (repo / "verify.py").read_bytes()
    home.store.put("runtime", "egin", Store(Path(native_state)).get("runtime", "egin"))
    monkeypatch.setattr(egin_runtime, "LOCAL_URL", mock_provider.url)
    replacement = "return min(100, max(0, value))"
    mock_provider.replies.extend([
        ("amazonia__edit_code", {"path": "percentage.py", "old": initial, "new": replacement}),
        "Ready for verification.",
    ])
    actions = Actions(home)
    acceptance = "Verify the bounds and interior values with verify.py"
    proposal = actions.propose("code_task", {
        "project": "repo", "task_id": kind, "write": True,
        "objective": acceptance, "model": "ollama-local:test",
        "preflight_tests": [argv], "verification_paths": ["verify.py"],
    }, "fixture")
    save_plan(actions, "repo", {"tasks": [{
        "id": kind, "objective": kind, "proposal": proposal["id"],
        "engineering": {"acceptance": acceptance, "questions": [], "decisions": [],
                        "glossary": {"clamp": "Constrain values to the supported range"}},
    }]}, expected=0)
    heading = "# Feature acceptance" if kind == "feature" else "# Behavior-preserving refactor"
    assert "# Requirements clarification" in proposal["parameters"]["guidance_snapshot"]
    assert heading in proposal["parameters"]["guidance_snapshot"]
    result = actions.execute(proposal["id"], "fixture", proposal["fingerprint"])
    assert heading in str(mock_provider.requests[0]["messages"])
    assert [call.code for call in calls] == [0]
    assert plan_view(actions, "repo")["tasks"][0]["status"] == "complete"
    worktree = Path(result["worktree"]["path"])
    assert (worktree / "verify.py").read_bytes() == verifier
    assert f"+    {replacement}" in git(worktree, "diff")
    assert not git(repo, "status", "--porcelain")
    with (worktree / "percentage.py").open("a", encoding="utf-8") as source:
        source.write("\n# Changed since verification\n")
    assert plan_view(actions, "repo")["tasks"][0]["status"] == "unverified"

    from amazonia.project_handoff import handoff, task_diff

    exported = handoff(Actions(home), "repo")
    assert "Plan revision 1" in exported and "Evidence unverified" in exported
    assert proposal["id"] in exported and "Recorded result SHA-256" in exported
    assert str(worktree) not in exported and replacement not in exported
    evidence = task_diff(home.store, "repo", kind, 1)
    assert evidence["evidence"] == "unverified" and replacement in evidence["diff"]
    with pytest.raises(Blocked, match="Plan changed"):
        task_diff(home.store, "repo", kind, 2)
    with pytest.raises(Blocked, match="No completed coding candidate"):
        task_diff(home.store, "other", kind, 0)
