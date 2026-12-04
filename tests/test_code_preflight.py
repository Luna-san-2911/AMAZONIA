"""Approved preflight, isolated execution and bounded Egin repairs."""
from pathlib import Path
import pytest
from amazonia.code import validate_preflight
from amazonia import project_worker as worker
from amazonia.process import Result
from amazonia.storage import Blocked, Store

def test_preflight_validation():
    assert validate_preflight([["python", "-m", "pytest", "-q"]]) == [["python", "-m", "pytest", "-q"]]
    assert validate_preflight(None) == []
    for invalid in (["echo"], [[""]], [[123]], [[str("x") + "\0"]], [["python"]] * 13):
        with pytest.raises(ValueError):
            validate_preflight(invalid)



def mock_worker(tmp_path, monkeypatch, codes):
    root = tmp_path / "work"
    root.mkdir()
    monkeypatch.setattr(worker, "prepare_worktree", lambda *_: {"id": "w-test", "path": str(root)})
    monkeypatch.setattr(worker, "verified_binary", lambda *_: (Path("egin"), "a"*64))
    monkeypatch.setattr(worker, "git", lambda *a, **k: "clean")
    monkeypatch.setattr(worker, "test_runtime_available", lambda *_: True)
    calls = []
    class FakeSession:
        def __init__(self, store, session, selection, instructions, functions):
            assert {f.__name__ for f in functions} == {"list_code", "read_code", "write_code"}
        def turn(self, prompt, *, timeout):
            calls.append(("turn", prompt, timeout))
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



def test_egin_fixes_failed_preflight_without_new_approval(tmp_path, monkeypatch):
    store, calls = mock_worker(tmp_path, monkeypatch, [1, 0])
    result = run(store, [["python", "-m", "pytest"]], max_preflight_repairs=1)
    assert result["preflight"]["passed"] is True
    assert result["preflight"]["repair_round"] == 1
    assert [c[0] for c in calls] == ["turn", "test", "turn", "test"]
    assert "SyntaxError" in calls[2][1]
    assert len(list((store.root / "code_runs" / "w-test").glob("preflight-*.json"))) == 2
    assert len(list((store.root / "code_runs" / "w-test").glob("turn-*.json"))) == 2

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
