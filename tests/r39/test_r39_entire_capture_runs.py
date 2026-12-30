"""A9: Entire capture follows each run's own Egin session, not run 0's.

A later code_task on the same task_id continues the worktree as a new run whose Egin checkpoint
is `<worktree>-r<N>` (worker_continuation.session_key). Capture used the run-0 session for it,
so it offered Entire the finished run-0 transcript again.
"""
from __future__ import annotations

import json
import subprocess

import pytest

from amazonia import entire_agent, project_worker as worker
from amazonia.entire_capture import capture_turn
from amazonia.storage import Store
from amazonia.worker_continuation import session_key
from r38.conftest import binary  # noqa: F401 - placeholder Egin binary fixture

from .test_r39_continuation import key, repo, run, scripted  # noqa: F401 - fixtures

WORK_ID = "w-" + "ab" * 20


def done(text):
    return {"status": "done", "inflight": False, "messages": [{"role": "assistant", "content": text}],
            "events": [{"type": "done", "text": text}], "stats": {"model_calls": 1}}


@pytest.fixture
def captured(tmp_path, monkeypatch):
    repo = tmp_path / "research"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True, capture_output=True, timeout=15)
    (repo / "README.md").write_text("fixture\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "README.md"], check=True, timeout=15)
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=T", "-c", "user.email=t@example.org", "commit", "-q",
                    "-m", "base"], check=True, capture_output=True, timeout=15)
    monkeypatch.chdir(repo)
    assert entire_agent.main(["install-hooks"]) == 0
    store = Store(tmp_path / "state")
    store.put("entire_capture_permissions", "code", {"enabled": True})
    monkeypatch.setattr("amazonia.managed_clients.client_command", lambda state, kind: ["entire"])
    events = []

    def runner(argv, **kwargs):
        events.append((argv[-1], json.loads(kwargs["input"])["session_id"]))
        return subprocess.CompletedProcess(argv, 0, b"", b"")

    real = subprocess.run
    monkeypatch.setattr("amazonia.entire_capture.subprocess.run",
                        lambda argv, **kw: runner(argv, **kw) if argv[0] == "entire" else real(argv, **kw))
    work = {"id": WORK_ID, "path": str(repo), "project": "code"}
    response = {"turn_events": [], "stats": {}, "text": "done"}
    return store, work, repo, events, response


def capture(store, work, response, tmp_path, run_number):
    cursor = {"run": run_number} if run_number else {}
    return capture_turn(store, "code", work, tmp_path, response, session_key(work, cursor))


def test_run_zero_keeps_the_original_session(captured, tmp_path):
    store, work, repo, events, response = captured
    store.put("egin_sessions", WORK_ID, done("run zero"))
    assert capture(store, work, response, tmp_path, 0)["capture"] == "captured_locally"
    assert events == [("session-start", WORK_ID), ("turn-start", WORK_ID), ("stop", WORK_ID)]
    saved = repo / ".git" / "amazonia-entire-sessions" / (WORK_ID + ".json")
    assert json.loads(saved.read_text())["messages"][0]["content"] == "run zero"
    assert store.get("entire_capture_receipts", WORK_ID)["session"] == WORK_ID


def test_a_continued_run_captures_its_own_session(captured, tmp_path):
    store, work, repo, events, response = captured
    store.put("egin_sessions", WORK_ID, done("run zero"))
    capture(store, work, response, tmp_path, 0)
    store.put("egin_sessions", WORK_ID + "-r1", done("run one"))
    assert capture(store, work, response, tmp_path, 1)["capture"] == "captured_locally"
    own = WORK_ID + "-r1"
    assert events[3:] == [("session-start", own), ("turn-start", own), ("stop", own)]
    sessions = repo / ".git" / "amazonia-entire-sessions"
    assert json.loads((sessions / (own + ".json")).read_text())["messages"][0]["content"] == "run one"
    assert json.loads((sessions / (WORK_ID + ".json")).read_text())["messages"][0]["content"] == "run zero"
    assert store.get("entire_capture_receipts", own)["session"] == own
    assert not store.get("entire_capture_warnings", WORK_ID)


def test_a_continued_run_does_not_capture_when_only_run_zero_finished(captured, tmp_path):
    """The old behaviour re-offered the finished run-0 transcript for an unfinished run 1."""
    store, work, repo, events, response = captured
    store.put("egin_sessions", WORK_ID, done("run zero"))
    store.put("egin_sessions", WORK_ID + "-r1", {**done("partial"), "status": "running"})
    assert capture(store, work, response, tmp_path, 1)["capture"] == "needs_reconciliation"
    assert events == []


def test_an_old_format_capture_record_still_loads(captured, tmp_path):
    """What the fixture-generating version wrote for run 0: a receipt keyed by the worktree ID, no run field."""
    store, work, repo, events, response = captured
    store.put("egin_sessions", WORK_ID, done("run zero"))
    store.put("entire_capture_receipts", WORK_ID,
              {"project": "code", "session": WORK_ID, "native_checkpoint_sha256": "0" * 64,
               "capture": "local_only", "output": str(repo / ".git" / "x.json")})
    assert capture(store, work, response, tmp_path, 0)["capture"] == "captured_locally"
    assert [name for name, _ in events] == ["turn-start", "stop"]  # the old receipt: session already begun
    assert set(store.get("entire_capture_receipts", WORK_ID)) == {
        "project", "session", "native_checkpoint_sha256", "capture", "output"}


def test_the_worker_passes_each_runs_own_session_to_capture(home, repo, scripted, monkeypatch):
    """End to end through run_worker: run 0 on the worktree ID, the continued run on `-r1`."""
    asked = []
    monkeypatch.setattr(worker, "capture_turn", lambda *args, **kwargs: asked.append(args[5] if len(args) > 5
                                                                                  else kwargs.get("session"))
                        or {"summary": "ok", "trace": "", "capture": "disabled"})
    run(home, "Alpha first step", _proposal="p-a")
    run(home, "Beta builds on alpha", _proposal="p-b")
    assert asked == [key(), key() + "-r1"]
