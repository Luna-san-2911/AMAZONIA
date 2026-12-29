"""F3.4 round 2, issue 3: the worker only experiments when it has run_experiment, and the
Docker engine is probed (mocked here) instead of reported as "not probed"."""
import subprocess

import pytest

from amazonia import chat_banner, project_worker as worker
from amazonia.effects import effect_ledger, no_effect
from amazonia.storage import Blocked, Store
from test_code_preflight import mock_worker, run

DOWN = ("failed to connect to the docker API at npipe:////./pipe/dockerDesktopLinuxEngine; "
        "check if the path is correct and if the daemon is running")


def _engine(monkeypatch, *, code=0, out="linux\n", err="", raises=None):
    """Mock the only Docker call of the probe; never touches a real engine."""
    from amazonia import worker_sandbox

    def fake(argv, **kwargs):
        assert argv[1] == "version" and 0 < kwargs["timeout"] <= 5
        if raises:
            raise raises
        return subprocess.CompletedProcess(argv, code, out, err)
    monkeypatch.setattr(worker_sandbox.shutil, "which", lambda name: "docker")
    monkeypatch.setattr(worker_sandbox.subprocess, "run", fake)


def _prompt(calls):
    return next(call[1] for call in calls if call[0] == "turn")


def test_worker_without_run_experiment_is_told_it_cannot_run_anything(tmp_path, monkeypatch):
    store, calls = mock_worker(tmp_path, monkeypatch, [])
    run(store, None)
    prompt = _prompt(calls)
    assert prompt.startswith("Fix parser")
    assert "no run_experiment tool" in prompt and "cannot run code or tests" in prompt
    assert "reason from the code" in prompt


def test_worker_with_only_approved_tests_is_not_told_to_run_its_own_commands(tmp_path, monkeypatch):
    store, calls = mock_worker(tmp_path, monkeypatch, [0])
    run(store, [["python", "-m", "pytest"]], max_preflight_repairs=1)
    prompt = _prompt(calls)
    assert "no run_experiment tool" in prompt and "check_approved_tests" in prompt
    assert "cannot run code or tests" not in prompt


def test_worker_with_exploration_is_told_the_engine_is_reachable(tmp_path, monkeypatch):
    store, calls = mock_worker(tmp_path, monkeypatch, [])
    monkeypatch.setattr(worker, "exploration_endpoint", lambda *_: "unix:///fixture.sock")
    seen = []

    class Session:
        def __init__(self, store, session, selection, instructions, functions):
            assert "run_experiment" in {f.__name__ for f in functions}

        def turn(self, prompt, *, timeout):
            seen.append(prompt)
            return {"text": "ready", "turn_events": [], "stats": {}}

    monkeypatch.setattr(worker, "EginSession", Session)
    run(store, None, exploration_seconds=30)
    assert "engine reachable" in seen[0] and "cannot run" not in seen[0]


def test_exploration_with_the_engine_down_fails_before_any_effect(tmp_path, monkeypatch):
    store, calls = mock_worker(tmp_path, monkeypatch, [])
    monkeypatch.setattr(worker, "exploration_endpoint", lambda *_: None)
    _engine(monkeypatch, code=1, out="", err=DOWN)
    with effect_ledger() as ledger:
        with pytest.raises(Blocked) as refused:
            run(store, None, exploration_seconds=30)
        assert no_effect(ledger, refused.value)
    text = str(refused.value)
    assert "engine unreachable: cannot connect" in text and "exploration_seconds" in text
    assert "npipe" not in text and calls == [] and not store.get("worker_runs", "w-test")


@pytest.mark.parametrize(("setup", "expected"), [
    ({}, "engine reachable"),
    ({"code": 1, "out": "", "err": DOWN}, "engine unreachable: cannot connect"),
    ({"code": 1, "out": "", "err": "boom\nmore"}, "engine unreachable: boom"),
    ({"out": "windows\n"}, "engine unreachable: not a Linux engine"),
    ({"raises": subprocess.TimeoutExpired("docker", 3)}, "engine unreachable: no answer"),
    ({"raises": OSError("denied")}, "engine unreachable: cannot start docker"),
])
def test_probe_reports_a_short_state(monkeypatch, setup, expected):
    from amazonia import worker_sandbox
    _engine(monkeypatch, **setup)
    state = worker_sandbox.engine_state()
    assert state.startswith(expected) and len(state) <= 90 and "\n" not in state


def test_banner_probes_the_engine_once_the_sandbox_is_set_up(tmp_path, monkeypatch):
    store = Store(tmp_path / "state")
    monkeypatch.setattr(chat_banner.shutil, "which", lambda name: "docker")
    store.put("runtime", "test_image", {"id": "sha256:" + "a" * 64, "smoke_passed": True})
    _engine(monkeypatch, code=1, out="", err=DOWN)
    assert "engine unreachable: cannot connect" in chat_banner.sandbox(store, probe=True)[0]
    assert "not probed" not in chat_banner.sandbox(store, probe=True)[0]
    _engine(monkeypatch)
    assert "engine reachable" in chat_banner.sandbox(store, probe=True)[0]
