"""Release gates for task state, transport recovery, budgets and durable observations."""
from types import SimpleNamespace

import pytest

from amazonia.budgets import coding_budget, remote_coding_options
from amazonia.coding_checks import matches_failure
from amazonia.egin_bridge import Capabilities, replay_safe_read, rpc
from amazonia.hub import snapshot
from amazonia.project_runtime import _poll_events
from amazonia.storage import Blocked, Store
from amazonia.task_runtime import advance, task_state, finish_turn
from amazonia.telemetry import report_event


def test_task_needs_evidence_and_preserves_outstanding_approval():
    task = task_state("do not log this", constraints={}, criteria=["reply"])
    with pytest.raises(Blocked):
        advance(task, "completed")
    with pytest.raises(Blocked):
        advance(task, "completed", satisfied=["reply"])
    task["last_success"] = "propose"
    assert finish_turn({"task": task}, {"status": "done", "events": [{"type": "done", "text": "OK"}]}) == "OK"
    assert task["phase"] == "awaiting_approval"
    assert "do not log" not in str(task)


def test_read_after_proposal_preserves_pending_phase():
    from amazonia.task_runtime import observe_tool
    task = task_state("review", constraints={}, criteria=["reply"])
    observe_tool(task, "propose", {"action": "remember"})
    observe_tool(task, "action_history", {"scope": "recent"})
    assert task["phase"] == "awaiting_approval"
    finish_turn({"task": task}, {"status": "done", "events": [{"type": "done", "text": "Done"}]})
    assert task["phase"] == "awaiting_approval"
    assert task["last_success"] == "action_history"


def test_replanning_guard_and_redacted_errors():
    attempts = []

    @replay_safe_read
    def lookup(query: str) -> str:
        """A fixture lookup."""
        attempts.append(query)
        if query != "corrected":
            raise OSError("PRIVATE " + query)
        return "ok"

    caps = Capabilities([lookup])
    caps.task = task_state("fixture", constraints={}, criteria=["reply"])

    def call(query):
        return rpc(caps, {"jsonrpc": "2.0", "method": "tools/call", "id": 1,
                          "params": {"name": "lookup", "arguments": {"query": query}}})["result"]

    for _ in range(2):
        failure = call("secret")
        assert failure["isError"] and "IO_ERROR" in str(failure)
        assert "secret" not in str(failure) + str(caps.task)
    assert "NO_PROGRESS" in str(call("secret"))
    assert len(attempts) == 2
    assert not call("corrected")["isError"]
    assert caps.dispatch_counts[1] == 0
    assert "last_failure" not in caps.task


@pytest.mark.parametrize("minutes", [3, 4, 5, 6, 60, 180])
def test_remote_budget_always_executable(minutes):
    budget = coding_budget(**remote_coding_options(minutes, [["pytest"]]))
    assert budget.timeout <= minutes * 60 - 60
    assert budget.timeout - budget.reserve(0, 0) >= 30
    assert budget.test_seconds >= 2 * budget.rounds


def test_matching_exit_alone_does_not_prove_a_regression():
    spec = {"exit_code": 1}
    check = {"exit_code": 1, "stderr": "ModuleNotFoundError: missing"}
    assert not matches_failure(check, spec)
    assert not matches_failure(check, {**spec, "failure_contains": "missing"})
    assert matches_failure({**check, "stderr": "AssertionError: wrong answer"}, spec)
    assert matches_failure({**check, "stderr": "wrong result"}, {**spec, "failure_contains": "wrong result"})


def test_telemetry_failure_is_visible_without_private_text(tmp_path):
    store = Store(tmp_path)
    assert not report_event(store, "code_preflight", "w-1", status="passed")
    report_event(store, "unsupported", "w-1", status="failed")
    view = snapshot(store)
    assert view["audit_warnings"] == 1 and view["activity"][0]["kind"] == "code_preflight"


def test_recurring_state_and_interrupted_event_commit(tmp_path, monkeypatch):
    store = Store(tmp_path)
    grant = SimpleNamespace(id="project", fingerprint="abc")
    store.put("autonomous_campaigns", "ref", {"campaign": "demo", "grant": grant.id})
    put = store.put

    def interrupted(category, key, row):
        if category == "autonomous_observations":
            raise OSError("interrupted")
        put(category, key, row)

    monkeypatch.setattr(store, "put", interrupted)
    with pytest.raises(OSError):
        _poll_events(store, grant, scheduler=None)
    monkeypatch.setattr(store, "put", put)
    for state in ("planned", "running", "planned", "planned"):
        store.put("states", "demo", {"status": state})
        _poll_events(store, grant, scheduler=None)
    events = store.items("autonomous_events")
    assert sorted(e["payload"]["generation"] for e in events) == [1, 2, 3]
