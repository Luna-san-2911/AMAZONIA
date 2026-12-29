import time
from amazonia import project_worker as worker
from amazonia.storage import Blocked
from r38.conftest import binary  # noqa: F401
from r39.test_r39_continuation import approved, execute, key, repo, scripted  # noqa: F401


def fail_once(monkeypatch):
    """Sets worker.capture_turn to a function that raises Blocked("Worker time budget exhausted")."""
    def failing_capture_turn(*args, **kwargs):
        raise Blocked("Worker time budget exhausted")
    monkeypatch.setattr(worker, "capture_turn", failing_capture_turn)


def test_a_new_objective_after_a_failure_in_the_same_turn_is_refused(home, repo, scripted, binary, monkeypatch):
    monkeypatch.setenv("AMAZONIA_MODEL", "ollama-local:fixture")
    home.store.put("user_turns", "replay", {"at": time.time() - 1})
    original = worker.capture_turn
    fail_once(monkeypatch)
    first = execute(home, approved(home, "Alpha first step"))
    assert first["status"] in {"failed", "needs_reconciliation"}
    monkeypatch.setattr(worker, "capture_turn", original)
    runs_before = len(scripted[0])
    second = execute(home, approved(home, "Beta something else"))
    assert second["status"] == "failed" and first["id"] in second["error"] and "user turn" in second["error"]
    assert len(scripted[0]) == runs_before  # the worker never ran


def test_the_next_user_turn_may_try_again(home, repo, scripted, binary, monkeypatch):
    monkeypatch.setenv("AMAZONIA_MODEL", "ollama-local:fixture")
    home.store.put("user_turns", "replay", {"at": time.time() - 1})
    original = worker.capture_turn
    fail_once(monkeypatch)
    first = execute(home, approved(home, "Alpha first step"))
    assert first["status"] in {"failed", "needs_reconciliation"}
    monkeypatch.setattr(worker, "capture_turn", original)
    # Advance the user turn time to simulate a new turn
    home.store.put("user_turns", "replay", {"at": time.time() + 1})
    second = execute(home, approved(home, "Beta something else"))
    # Only this turn's rule is lifted: the unresolved run still refuses a new contract on its own.
    assert "user turn" not in str(second.get("error")) and "unresolved" in str(second.get("error"))


def test_another_task_id_is_not_affected(home, repo, scripted, binary, monkeypatch):
    monkeypatch.setenv("AMAZONIA_MODEL", "ollama-local:fixture")
    home.store.put("user_turns", "replay", {"at": time.time() - 1})
    original = worker.capture_turn
    fail_once(monkeypatch)
    first = execute(home, approved(home, "Alpha first step"))
    assert first["status"] in {"failed", "needs_reconciliation"}
    monkeypatch.setattr(worker, "capture_turn", original)
    # Different task_id should not be affected
    second = execute(home, approved(home, "Beta something else", task_id="fix-2"))
    assert second["status"] == "completed"
    assert "user turn" not in str(second.get("error"))
