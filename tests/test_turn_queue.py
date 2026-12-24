"""Verify persistent limits, restart recovery and real native queue slices."""
import json
from pathlib import Path
import os
import time
import subprocess
import sys

import pytest

from amazonia import egin_runtime, turn_queue
from amazonia.actions import Actions
from amazonia.core_tools import create_tools
from amazonia.home import Home
from amazonia.session_registry import open_interactive
from amazonia.storage import Blocked, Store


def seed(home, model="ollama-local:test"):
    with open_interactive(home.store, "queue", model) as key:
        home.store.put("egin_sessions", key, {"status": "running", "inflight": False})


def test_day_simulation_with_restarts_and_cancel(tmp_path, monkeypatch):
    root, vault = tmp_path / "state", tmp_path / "vault"
    home = Home(root, vault)
    seed(home)
    clock = [1000]
    monkeypatch.setattr(turn_queue.time, "time", lambda: clock[0])
    calls = []

    def resume(home, session, **kwargs):
        calls.append(kwargs)
        return {"status": "paused", "checkpoint": turn_queue._checkpoint(home.store, session)}

    monkeypatch.setattr(turn_queue, "resume", resume)
    turn_queue.operate(home, "queue", "enqueue", steps=30, seconds=900, hours=24)
    for hour in range(24):
        clock[0] = 1000 + hour * 3600
        home = Home(root, vault)
        result = turn_queue.operate(home, "queue", "tick")
        assert result["steps_left"] == 29 - hour
        assert result["seconds_left"] == 870 - hour * 30
        home.ssh_sessions.close()
    clock[0] = 1000 + 24 * 3600
    assert turn_queue.schedule(home, "queue", polls=2, interval=1)["reason"] == "cumulative_limit_reached"
    assert len(calls) == 24


def test_pause_cancel_and_uncertain_reservation(tmp_path):
    home = Home(tmp_path / "state", tmp_path / "vault")
    seed(home)
    op = lambda action, **limits: turn_queue.operate(home, "queue", action, **limits)
    op("enqueue", steps=3, seconds=90, hours=1)
    op("pause")
    assert op("tick")["steps_left"] == 3
    op("continue")

    child = subprocess.run([sys.executable, "-c", """
import os
import sys
from pathlib import Path
from amazonia import turn_queue
from amazonia.home import Home

def stop(*args, **kwargs):
    os._exit(47)

turn_queue.resume = stop
turn_queue.schedule(Home(Path(sys.argv[1]), Path(sys.argv[2])), "queue", polls=1, interval=1)
""", str(home.store.root), str(home.vault.root)], timeout=15)
    assert child.returncode == 47
    assert op("tick")["reason"] == "interrupted_slice_requires_reconciliation"
    assert op("show")["steps_left"] == 2
    # A distinct local session can be cancelled before its first tick.
    with open_interactive(home.store, "cancel", "ollama-local:test") as key:
        home.store.put("egin_sessions", key, {"status": "running", "inflight": False})
    turn_queue.operate(home, "cancel", "enqueue", steps=2, seconds=60, hours=1)
    turn_queue.operate(home, "cancel", "cancel")
    assert turn_queue.operate(home, "cancel", "tick")["reason"] == "operator_cancelled"
    with pytest.raises(Blocked, match="already has"):
        op("enqueue", steps=3, seconds=90, hours=1)


def test_native_loopback_queue_soak(tmp_path, monkeypatch, mock_provider):
    state = os.environ.get("AMAZONIA_EGIN_TEST_STATE")
    if not state:
        pytest.skip("Installed Egin required")
    monkeypatch.setattr(egin_runtime, "LOCAL_URL", mock_provider.url)
    root, vault = tmp_path / "state", tmp_path / "vault"
    home = Home(root, vault)
    home.store.put("runtime", "vault", {"path": str(vault)})
    home.store.put("runtime", "egin", Store(Path(state)).get("runtime", "egin"))
    model = "ollama-local:test"
    actions = Actions(home)
    proposal = actions.propose("remember", {"project": "sample", "text": "fixture"}, "queue")
    actions.reject(proposal["id"], "queue")
    arguments = {"scope": "result", "proposal_id": proposal["id"]}
    mock_provider.replies.extend([("amazonia__action_history", arguments)] * 4 + ["rejected"])
    with open_interactive(home.store, "queue", model) as key:
        agent = egin_runtime.EginSession(home.store, key, model, "",
                                         create_tools(home, actions, "queue"), local_session=True)
        with pytest.raises(egin_runtime.TurnBudgetExhausted):
            agent.turn("Inspect " + json.dumps(arguments), max_steps=1, timeout=30)
    turn_queue.operate(home, "queue", "enqueue", steps=4, seconds=120, hours=1)
    child_source = """
import sys
from amazonia import egin_runtime
from amazonia.cli import main

egin_runtime.LOCAL_URL = sys.argv.pop(1)
sys.argv[0] = "amazonia"
raise SystemExit(main())
"""
    for left in (2, 0):
        child = subprocess.run([sys.executable, "-c", child_source, mock_provider.url,
                                "turn-queue", "schedule", "queue", "--state", str(root),
                                "--polls", "2", "--interval", "1"],
                               capture_output=True, text=True, timeout=75)
        assert child.returncode == 0, child.stderr
        result = json.loads(child.stdout)
        assert result["queue"]["steps_left"] == left
        assert result["reason"] == ("poll_limit_reached" if left else "turn_completed")
    assert len(mock_provider.requests) == 5
    assert actions.get(proposal["id"], "queue")["status"] == "rejected"

def test_scheduler_honors_cancellation_between_polls(tmp_path, monkeypatch):
    from amazonia.storage import local_lock

    home = Home(tmp_path / "state", tmp_path / "vault")
    seed(home)
    turn_queue.operate(home, "queue", "enqueue", steps=3, seconds=90, hours=1)
    calls = []

    def resume(home, session, **kwargs):
        calls.append(kwargs)
        return {"status": "paused", "checkpoint": turn_queue._checkpoint(home.store, session)}

    def cancel(_):
        with pytest.raises(Blocked, match="scheduler already active"):
            turn_queue.schedule(home, "queue", polls=1, interval=1)
        turn_queue.operate(home, "queue", "cancel")

    lock = home.store.root / "queue_locks/queue.lock"
    with local_lock(lock, "busy"), pytest.raises(Blocked, match="Queue owner is busy"):
        turn_queue.schedule(home, "queue", polls=1, interval=1)
    monkeypatch.setattr(turn_queue, "resume", resume)
    monkeypatch.setattr(turn_queue.time, "sleep", cancel)
    row = turn_queue.schedule(home, "queue", polls=3, interval=1)
    assert row["reason"] == "operator_cancelled"
    assert row["queue"]["steps_left"] == 2 and len(calls) == 1
