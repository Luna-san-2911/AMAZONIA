"""P5.8: `amazonia turn-queue clear` moves a stopped row to history and frees the chat."""
import argparse
import os
import subprocess
import sys

import pytest

from amazonia import cli, session_attention, turn_queue
from amazonia.home import Home
from amazonia.session_registry import open_interactive
from amazonia.storage import Blocked

from amazonia import turn_queue_clear  # fails on the old code


@pytest.fixture
def home(tmp_path):
    home = Home(tmp_path / "state", tmp_path / "vault")
    with open_interactive(home.store, "queue", "ollama-local:test") as key:
        home.store.put("egin_sessions", key, {"status": "running", "inflight": False})
    turn_queue.operate(home, "queue", "enqueue", steps=3, seconds=90, hours=1)
    yield home
    home.ssh_sessions.close()


def set_row(home, status, reason):
    row = home.store.get("turn_queue", "queue")
    row.update(status=status, reason=reason)
    home.store.put("turn_queue", "queue", row)
    return row


def history(home):
    return home.store.items(turn_queue_clear.HISTORY)


@pytest.mark.parametrize("status,reason", [
    ("completed", "turn_completed"), ("cancelled", "operator_cancelled"),
    *[("blocked", r) for r in sorted(turn_queue_clear.NO_EFFECT)]])
def test_clear_terminal_states_then_enqueue(home, status, reason):
    row = set_row(home, status, reason)
    checkpoint = home.store.get("egin_sessions", home.store.get("interactive_sessions", "queue")["egin_id"])
    result = turn_queue_clear.clear(home, "queue")
    assert home.store.get("turn_queue", "queue") is None
    [record] = history(home)
    assert record["row"] == row and record["previous_status"] == status and record["reason"] == reason
    assert "cleared_at" in record and "reconciled_by_terminal" not in record
    assert result["history"] == turn_queue_clear.history_key("queue", row)
    assert home.store.get("egin_sessions", home.store.get("interactive_sessions", "queue")["egin_id"]) == checkpoint
    assert turn_queue.operate(home, "queue", "enqueue", steps=1, seconds=30, hours=1)["status"] == "queued"


def test_old_enqueue_refused_existing_blocked_row(home):
    set_row(home, "blocked", "cumulative_limit_reached")
    with pytest.raises(Blocked, match="already has a queue record"):
        turn_queue.operate(home, "queue", "enqueue", steps=1, seconds=30, hours=1)


@pytest.mark.parametrize("status,hint", [("running", "show"), ("queued", "cancel"), ("paused", "cancel")])
def test_refuses_live_rows(home, status, hint):
    row = set_row(home, status, "x")
    with pytest.raises(Blocked, match=hint):
        turn_queue_clear.clear(home, "queue")
    assert home.store.get("turn_queue", "queue") == row and history(home) == []


@pytest.mark.parametrize("reason", ["slice_failed_requires_reconciliation",
                                    "interrupted_slice_requires_reconciliation", "unknown_future_reason"])
def test_reconcile_reasons(home, reason):
    row = set_row(home, "blocked", reason)
    with pytest.raises(Blocked, match="/work"):
        turn_queue_clear.clear(home, "queue")
    with pytest.raises(Blocked, match="confirmation"):
        turn_queue_clear.clear(home, "queue", reconciled=True)
    with pytest.raises(Blocked, match="confirmation"):
        turn_queue_clear.clear(home, "queue", reconciled=True, confirm=lambda s, r: False)
    assert home.store.get("turn_queue", "queue") == row and history(home) == []
    record = turn_queue_clear.clear(home, "queue", reconciled=True, confirm=lambda s, r: s == "queue")
    assert record["reconciled_by_terminal"] is True and home.store.get("turn_queue", "queue") is None


def test_terminal_confirm_refuses_without_tty(monkeypatch):
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False, raising=False)
    monkeypatch.setattr("builtins.input", lambda _: pytest.fail("prompted without a TTY"))
    assert turn_queue_clear.terminal_confirm("queue", {"reason": "x"}) is False
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True, raising=False)
    monkeypatch.setattr("builtins.input", lambda _: "queue")
    assert turn_queue_clear.terminal_confirm("queue", {"reason": "x"}) is True


def test_crash_between_history_and_removal_is_finished(home, monkeypatch):
    row = set_row(home, "blocked", "checkpoint_changed")
    monkeypatch.setattr(turn_queue_clear.os, "unlink", lambda p: (_ for _ in ()).throw(OSError("crash")))
    with pytest.raises(OSError):
        turn_queue_clear.clear(home, "queue")
    [first] = history(home)
    assert home.store.get("turn_queue", "queue") == row
    monkeypatch.undo()
    turn_queue_clear.clear(home, "queue")
    assert history(home) == [first] and home.store.get("turn_queue", "queue") is None


def test_busy_lock_refused(home):
    set_row(home, "cancelled", "operator_cancelled")
    lock = home.store.root / "queue_locks" / "queue.lock"
    code = ("import sys,time; from amazonia.storage import local_lock\n"
            "with local_lock(__import__('pathlib').Path(sys.argv[1]), 'busy'):\n"
            "    print('held', flush=True); time.sleep(30)")
    child = subprocess.Popen([sys.executable, "-c", code, str(lock)], stdout=subprocess.PIPE, text=True)
    try:
        assert child.stdout.readline().strip() == "held"
        with pytest.raises(Blocked, match="busy"):
            turn_queue_clear.clear(home, "queue")
        assert home.store.get("turn_queue", "queue") is not None
    finally:
        child.kill()
        child.wait()


def test_cli_parser_and_flag_scope(home, monkeypatch, capsys):
    set_row(home, "cancelled", "operator_cancelled")
    root = home.store.root
    home.ssh_sessions.close()
    monkeypatch.setattr(sys, "argv", ["amazonia", "turn-queue", "clear", "queue", "--state", str(root)])
    assert cli.main() == 0
    assert '"cleared": "queue"' in capsys.readouterr().out
    args = argparse.Namespace(state=root, session="queue", operation="show", reconciled=True,
                              steps=None, seconds=None, hours=None, polls=None, interval=None)
    with pytest.raises(ValueError, match="reconciled"):
        turn_queue.cli(args)


def test_attention_suggests_clear_after_work_and_drops_cleared(home):
    set_row(home, "blocked", "slice_failed_requires_reconciliation")
    [row] = session_attention.listing(home.store, "queue")
    commands = [f["next"] for f in row["attention"]]
    work = commands.index("/work")
    clear = next(i for i, c in enumerate(commands) if c.startswith("amazonia turn-queue clear queue --reconciled"))
    assert work < clear
    turn_queue_clear.clear(home, "queue", reconciled=True, confirm=lambda s, r: True)
    [row] = session_attention.listing(home.store, "queue")
    assert not any(f["flag"].startswith("queue_") for f in row["attention"])


def test_no_model_tool_or_home_action():
    import amazonia
    src = os.path.dirname(amazonia.__file__)
    users = [n for n in os.listdir(src) if n.endswith(".py") and n not in {"turn_queue.py", "turn_queue_clear.py",
             "session_attention.py"} and "turn_queue_clear" in open(os.path.join(src, n), encoding="utf-8").read()]
    assert users == []


def egin_key(home):
    return home.store.get("interactive_sessions", "queue")["egin_id"]


def test_reconciled_requires_settled_egin_and_records_checkpoint(home):
    set_row(home, "blocked", "slice_failed_requires_reconciliation")
    home.store.put("egin_sessions", egin_key(home), {"status": "running", "inflight": {"step": 1}})
    asked = []
    with pytest.raises(Blocked, match="not settled"):
        turn_queue_clear.clear(home, "queue", reconciled=True, confirm=lambda s, r: asked.append(s) or True)
    assert asked == [] and home.store.get("turn_queue", "queue") is not None
    home.store.put("egin_sessions", egin_key(home), {"status": "running", "inflight": False})
    expected = turn_queue._checkpoint(home.store, "queue")
    record = turn_queue_clear.clear(home, "queue", reconciled=True, confirm=lambda s, r: True)
    assert record["checkpoint"] == expected


def test_row_changed_after_confirmation_is_refused(home):
    set_row(home, "blocked", "slice_failed_requires_reconciliation")

    def confirm(session, row):
        set_row(home, "blocked", "interrupted_slice_requires_reconciliation")
        return True
    with pytest.raises(Blocked, match="changed after confirmation"):
        turn_queue_clear.clear(home, "queue", reconciled=True, confirm=confirm)
    assert home.store.get("turn_queue", "queue")["reason"] == "interrupted_slice_requires_reconciliation"
    assert history(home) == []


def test_confirmation_is_asked_before_the_lock(home):
    set_row(home, "blocked", "slice_failed_requires_reconciliation")
    lock = home.store.root / "queue_locks" / "queue.lock"

    def confirm(session, row):
        from amazonia.storage import local_lock
        with local_lock(lock, "probe"):  # would raise if clear already held it
            return True
    turn_queue_clear.clear(home, "queue", reconciled=True, confirm=confirm)


def test_crash_between_put_and_verify_is_finished(home, monkeypatch):
    row = set_row(home, "cancelled", "operator_cancelled")
    real_get = home.store.get
    state = {"crash": True}

    def get(category, key, default=None):
        value = real_get(category, key, default)
        if category == turn_queue_clear.HISTORY and value is not None and state["crash"]:
            raise OSError("crash after put")
        return value
    monkeypatch.setattr(home.store, "get", get)
    with pytest.raises(OSError):
        turn_queue_clear.clear(home, "queue")
    state["crash"] = False
    assert real_get("turn_queue", "queue") == row and len(history(home)) == 1
    turn_queue_clear.clear(home, "queue")
    assert len(history(home)) == 1 and real_get("turn_queue", "queue") is None


def test_two_clear_enqueue_cycles_keep_two_records(home, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(turn_queue.time, "time", lambda: clock[0])
    for _ in range(2):
        turn_queue.operate(home, "queue", "cancel")
        turn_queue_clear.clear(home, "queue")
        clock[0] += 10
        turn_queue.operate(home, "queue", "enqueue", steps=1, seconds=30, hours=1)
    assert len(history(home)) == 2 and home.store.get("turn_queue", "queue")["status"] == "queued"
