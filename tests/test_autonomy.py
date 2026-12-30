"""R37: terminal-granted workspace autonomy, stall detection and prompt migration."""
import hashlib
from copy import deepcopy

import pytest

from amazonia import autonomy, egin_runtime as runtime, home_migration
from amazonia import project_worker as worker
from amazonia.budgets import coding_budget
from amazonia.process import Result
from amazonia.skills import AGENT
from amazonia.storage import Blocked, Store
from test_code_preflight import mock_worker, run


def test_grant_is_terminal_only_and_revocable(tmp_path):
    store = Store(tmp_path / "state")
    assert autonomy.status(store)["mode"] == "supervised"
    grant = autonomy.set_workspace(store, True)
    assert autonomy.workspace_limits(store) == (autonomy.AUTONOMOUS, grant["digest"])
    assert "cluster submissions" in autonomy.status(store)["unchanged"]
    # A record the model could forge without the terminal digest is refused.
    store.put("autonomy", "workspace", {**grant, "limits": {**grant["limits"], "experiments": 999}})
    with pytest.raises(Blocked, match="invalid"):
        autonomy.workspace_limits(store)
    autonomy.set_workspace(store, False)
    assert autonomy.workspace_limits(store) == (autonomy.SUPERVISED, None)


def test_supervised_budget_is_unchanged_and_autonomy_raises_it():
    tests = [["python", "-m", "pytest"]]
    with pytest.raises(ValueError, match="three"):
        coding_budget(write=True, timeout=1800, preflight_tests=tests, max_preflight_repairs=4)
    with pytest.raises(ValueError, match="0–300"):
        coding_budget(write=True, timeout=1800, exploration_seconds=600)
    budget = coding_budget(write=True, timeout=1800, preflight_tests=tests, preflight_timeout=120,
                           max_preflight_repairs=5, exploration_seconds=600, limits=autonomy.AUTONOMOUS)
    assert budget.repairs == 5 and budget.exploration == 600


def test_autonomous_worker_experiments_more(tmp_path, monkeypatch):
    store, calls = mock_worker(tmp_path, monkeypatch, [0])
    autonomy.set_workspace(store, True)
    monkeypatch.setattr(worker, "exploration_endpoint", lambda *_: "unix:///fixture.sock")
    commands = []

    def sandbox(store, root, argv, *, timeout, limit, endpoint):
        assert 0 < timeout <= 120
        commands.append(argv)
        return Result(1, "", "synthetic failure")

    class Session:
        def __init__(self, store, session, selection, instructions, functions):
            assert "Workspace autonomy is granted" in instructions
            self.experiment = next(f for f in functions if f.__name__ == "run_experiment")

        def turn(self, prompt, *, timeout, max_steps=30):
            assert max_steps == 60
            for _ in range(32):
                if self.experiment(["python", "-c", "pass"])["status"] == "exploration_budget_exhausted":
                    break
            return {"text": "ready", "turn_events": [], "stats": {}}

    monkeypatch.setattr(worker, "EginSession", Session)
    monkeypatch.setattr(worker, "offline_test", sandbox)
    result = run(store, [["python", "-m", "pytest"]], timeout=1800, exploration_seconds=1200)
    assert len(commands) > 8
    assert result["preflight"]["passed"]


def test_autonomous_worker_stops_when_failure_repeats(tmp_path, monkeypatch):
    store, calls = mock_worker(tmp_path, monkeypatch, [1, 1, 1, 1])
    autonomy.set_workspace(store, True)
    with pytest.raises(Blocked, match="Stalled"):
        run(store, [["python", "-m", "pytest"]], timeout=900, max_preflight_repairs=3)
    # Two identical failures stop the loop instead of spending all four rounds.
    assert [c[0] for c in calls] == ["turn", "test", "turn", "test"]
    assert store.get("worker_runs", "w-test")["status"] == "stalled"


def test_supervised_worker_keeps_spending_rounds_on_repeated_failure(tmp_path, monkeypatch):
    store, calls = mock_worker(tmp_path, monkeypatch, [1, 1, 1])
    with pytest.raises(Blocked, match="bounded repair attempts"):
        run(store, [["python", "-m", "pytest"]], max_preflight_repairs=2)
    assert [c[0] for c in calls].count("test") == 3


@pytest.mark.parametrize("outcome", ["settled", "paused", "inflight"])
def test_r36_home_chat_migrates_to_the_current_prompt(outcome):
    """R36 chats written by 746ccda code (tests/fixtures/r38_p35_generate.py); never in flight."""
    import json
    from pathlib import Path
    fixture = json.loads((Path(__file__).parent / "fixtures" / "r38-p35-r36-home.json").read_text(encoding="utf-8"))
    session = fixture["sessions"]["r36-generic-" + outcome]
    original = fixture["records"]["egin_sessions"][session["egin_id"]]
    binary = hashlib.sha256(b"test-only binary placeholder").hexdigest()
    identity = [runtime.EGIN_REVISION, binary, session["selection"], runtime.definition_settings(session["selection"])]
    state = deepcopy(original)
    assert runtime._upgrade_home_prompt(state, identity, "Current prompt", "next") == (outcome != "inflight")
    if outcome == "inflight":
        assert state == original
        return
    assert state["messages"][0]["content"] == "Current prompt\n\n# Environment\nWorking directory: /workspace. Commands and relative paths run there."
    assert state["messages"][1:] == original["messages"][1:]
    assert state["previous_definition"]["release"] == "R36"


def test_shipped_prompt_requires_verification_and_honesty():
    text = AGENT.joinpath("instructions.md").read_text(encoding="utf-8")
    assert "Verify before you reply" in text and "unverified" in text
    assert "immediately without tools" not in AGENT.joinpath("bounded_turn.md").read_text(encoding="utf-8")
    assert hashlib.sha256((text.strip() + "\n").encode()).hexdigest() != home_migration.R36_HOME_PROMPT_SHA256
