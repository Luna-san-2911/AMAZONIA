"""Pre-submission Pi sandbox tests: explicitly approved, bounded and fail closed."""
import json
from pathlib import Path

import pytest

from amazonia.code import pi_worker, validate_preflight
from amazonia.process import Result
from amazonia.storage import Blocked, Store


def test_preflight_validation():
    assert validate_preflight([["python", "-m", "pytest", "-q"]]) == [["python", "-m", "pytest", "-q"]]
    assert validate_preflight(None) == []
    for invalid in (["echo"], [[""]], [[123]], [[str("x") + "\0"]], [["python"]] * 13):
        with pytest.raises(ValueError):
            validate_preflight(invalid)


def mock_pi(tmp_path, monkeypatch, checks):
    import amazonia.code as code
    root = tmp_path / "work"
    root.mkdir()
    wrapper = tmp_path / "wrapper"
    wrapper.write_text("#!/bin/sh\nexit 0\n")
    wrapper.chmod(0o700)
    monkeypatch.setenv("AMAZONIA_PI_SANDBOX", str(wrapper))
    monkeypatch.setattr(code, "prepare_worktree",
                        lambda *_: {"id": "w-test", "path": str(root)})
    monkeypatch.setattr(code.shutil, "which",
                        lambda name: "/usr/bin/pi" if name == "pi" else None)
    monkeypatch.setattr(code, "git",
                        lambda *_args, **_kwargs: "clean")
    called = []
    def fake_run(argv, **kw):
        called.append((argv, kw))
        if len(called) == 1:
            return Result(0, json.dumps({
                "type": "message_end", "message": {"role": "assistant",
                "content": [{"type": "text", "text": "code ready"}]}}), "")
        return Result(checks[len(called) - 2], "test output", "failure" if checks[len(called) - 2] else "")
    monkeypatch.setattr(code, "run", fake_run)
    return Store(tmp_path / "home"), called, wrapper


def test_passed_preflight_is_independently_run(tmp_path, monkeypatch):
    store, called, wrapper = mock_pi(tmp_path, monkeypatch, [0, 0])
    result = pi_worker(store, project="repo", task_id="task", objective="Fix parser",
                       preflight_tests=[["python", "-m", "compileall", "-q", "."],
                                        ["python", "-m", "pytest", "-q"]],
                       preflight_timeout=60, timeout=300, max_preflight_repairs=0)
    assert result["preflight"]["passed"] is True
    assert len(called) == 3
    assert called[0][0][0] == str(wrapper)
    assert called[0][1]["timeout"] == 240
    assert called[1][0][2:] == ["python", "-m", "compileall", "-q", "."]
    assert called[2][0][2:] == ["python", "-m", "pytest", "-q"]
    assert Path(result["preflight"]["evidence"]).is_file()


def test_failed_preflight_preserves_evidence_and_blocks_completion(tmp_path, monkeypatch):
    store, called, _ = mock_pi(tmp_path, monkeypatch, [1])
    with pytest.raises(Blocked, match="preflight failed"):
        pi_worker(store, project="repo", task_id="task", objective="Fix parser",
                  preflight_tests=[["python", "-m", "pytest", "-q"]],
                  preflight_timeout=60, timeout=300, max_preflight_repairs=0)
    assert len(called) == 2
    assert list((store.root / "code_runs" / "w-test").glob("preflight-*.json"))


def test_preflight_cannot_exceed_approved_total(tmp_path, monkeypatch):
    store, called, _ = mock_pi(tmp_path, monkeypatch, [0])
    with pytest.raises(ValueError, match="Reserve"):
        pi_worker(store, project="repo", task_id="task", objective="Fix parser",
                  preflight_tests=[["python", "--version"]],
                  preflight_timeout=180, timeout=180, max_preflight_repairs=0)
    assert not called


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


def test_pi_fixes_a_failed_preflight_without_new_approval(tmp_path, monkeypatch):
    import amazonia.code as code
    store, called, _ = mock_pi(tmp_path, monkeypatch, [1, 0])
    called.clear()
    responses = iter([
        Result(0, json.dumps({"type": "message_end",
                              "message": {"role": "assistant",
                                          "content": [{"type": "text", "text": "initial"}]}}), ""),
        Result(1, "", "SyntaxError: invalid syntax"),
        Result(0, json.dumps({"type": "message_end",
                              "message": {"role": "assistant",
                                          "content": [{"type": "text", "text": "fixed"}]}}), ""),
        Result(0, "tests passed", ""),
    ])
    def fake(argv, **kw):
        called.append((argv, kw))
        return next(responses)
    monkeypatch.setattr(code, "run", fake)
    result = pi_worker(store, project="repo", task_id="task", objective="Fix parser",
                       preflight_tests=[["python", "-m", "pytest", "-q"]],
                       preflight_timeout=60, timeout=300, max_preflight_repairs=1)
    assert result["preflight"]["passed"] is True
    assert result["preflight"]["repair_round"] == 1
    assert result["summary"] == "fixed"
    assert len(called) == 4
    assert "SyntaxError" in called[2][0][-1]
    assert len(list((store.root / "code_runs" / "w-test").glob("preflight-*.json"))) == 2
    assert len(list((store.root / "code_runs" / "w-test").glob("repair-*.jsonl"))) == 1


def test_pi_stops_after_approved_repair_limit(tmp_path, monkeypatch):
    import amazonia.code as code
    store, called, _ = mock_pi(tmp_path, monkeypatch, [1, 1])
    called.clear()
    pi_message = json.dumps({"type": "message_end",
                             "message": {"role": "assistant",
                                         "content": [{"type": "text", "text": "attempted"}]}})
    responses = iter([Result(0, pi_message, ""), Result(1, "", "broken"),
                      Result(0, pi_message, ""), Result(1, "", "still broken")])
    monkeypatch.setattr(code, "run", lambda *a, **kw: (called.append(a), next(responses))[1])
    with pytest.raises(Blocked, match="bounded repair attempts"):
        pi_worker(store, project="repo", task_id="task", objective="Fix parser",
                  preflight_tests=[["python", "-m", "pytest", "-q"]],
                  preflight_timeout=60, timeout=300, max_preflight_repairs=1)
    assert len(called) == 4
