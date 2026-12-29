"""R40 P1: ChatEngine.approve refusals and events, turn_finished warnings, first-step compaction."""
from __future__ import annotations

import json

import pytest

from amazonia import chat_engine, egin_runtime
from amazonia import events as ev
from amazonia.actions import Actions
from amazonia.chat_engine import ChatEngine
from amazonia.core_tools import create_tools
from amazonia.egin_runtime import EginSession
from amazonia.process import Result
from amazonia.storage import Blocked
from amazonia.tool_errors import ToolError
from r38.conftest import binary, home, remote  # noqa: F401 - fixtures
from r40.test_r40_acp import register_project
from r40.test_r40_events import two_step_script

SESSION = "approve-chat"
MODEL = "ollama-local:fixture"


def engine_for(home, turn=None):
    agent = EginSession(home.store, SESSION, MODEL, "", [], runner=lambda *a, **k: pytest.fail("no step"),
                        local_session=True)
    agent.turn = turn or (lambda message, *, progress, **kw: {"text": "after", "turn_events": []})
    return ChatEngine(home, agent, Actions(home), SESSION), agent


def plain(home, tmp_path, name="cedar"):
    return Actions(home).propose("register_project", register_project(home, tmp_path, name), SESSION)


def test_approve_runs_once_emits_approval_result_and_streams_the_follow_up(home, tmp_path):
    seen, prompts = [], []

    def turn(message, *, progress, **kw):
        prompts.append(message)
        progress("model_waiting", "")
        return {"text": "after", "turn_events": []}

    engine, _ = engine_for(home, turn)
    rec = plain(home, tmp_path)
    outcome = engine.approve(rec["id"], rec["fingerprint"], ev.EventBus(SESSION, seen.append))
    assert outcome.status == "executed" and outcome.reply["text"] == "after"
    kinds = [e["type"] for e in seen]
    assert kinds[0] == "approval_result" and seen[0]["status"] == "executed" and seen[0]["id"] == rec["id"]
    assert "model_waiting" in kinds and kinds[-1] == "turn_finished" and seen[-1]["warnings"] == []
    assert Actions(home).get(rec["id"], SESSION)["status"] == "completed" and len(prompts) == 1
    with pytest.raises(Blocked, match="no longer pending"):
        engine.approve(rec["id"], rec["fingerprint"])
    assert len(prompts) == 1  # never executed twice


def test_approve_refuses_floor_and_never_auto_even_called_directly(home, tmp_path, monkeypatch):
    engine, _ = engine_for(home)
    never = Actions(home).propose("remember", {"project": "coffee", "text": "note"}, SESSION)
    with pytest.raises(Blocked, match="trusted terminal"):
        engine.approve(never["id"], never["fingerprint"])
    rec = plain(home, tmp_path)
    monkeypatch.setattr(chat_engine, "is_floor", lambda name: True)
    with pytest.raises(Blocked, match="trusted terminal"):
        engine.approve(rec["id"], rec["fingerprint"])
    assert all(Actions(home).get(r["id"], SESSION)["status"] == "pending" for r in (never, rec))


def test_approve_refuses_a_different_fingerprint(home, tmp_path):
    engine, _ = engine_for(home)
    rec = plain(home, tmp_path)
    with pytest.raises(Blocked, match="fingerprint"):
        engine.approve(rec["id"], "0" * 64)
    assert Actions(home).get(rec["id"], SESSION)["status"] == "pending"


def test_approve_refuses_expired_and_archived_proposals(home, tmp_path, monkeypatch):
    engine, _ = engine_for(home)
    rec = plain(home, tmp_path)

    def stale(store, record):
        raise ToolError("OPERATION_BLOCKED", "expired", state="expired_age")

    monkeypatch.setattr("amazonia.proposal_expiry.require_fresh", stale)
    with pytest.raises(ToolError):
        engine.approve(rec["id"], rec["fingerprint"])
    monkeypatch.undo()
    monkeypatch.setattr("amazonia.session_registry.predecessor_proposals", lambda store, session: {rec["id"]: "old-chat"})
    with pytest.raises(Blocked, match="archived chat"):
        engine.approve(rec["id"], rec["fingerprint"])
    assert Actions(home).get(rec["id"], SESSION)["status"] == "pending"


def test_reject_emits_approval_result(home, tmp_path):
    engine, _ = engine_for(home)
    rec = plain(home, tmp_path)
    seen = []
    engine.reject(rec["id"], ev.EventBus(SESSION, seen.append))
    assert [(e["type"], e["status"]) for e in seen] == [("approval_result", "rejected")]
    assert Actions(home).get(rec["id"], SESSION)["status"] == "rejected"


# turn_finished warnings

@pytest.mark.parametrize("task,codes", [
    ({}, []),
    ({"cut_tool_calls_dispatched": ["propose"]}, ["cut_tool_calls_dispatched"]),
    ({"cut_tool_calls_dispatched": ["propose"], "cut_unsafe_dispatch": True, "phase": "blocked"},
     ["cut_tool_calls_dispatched", "cut_unsafe_dispatch"]),
    ({"phase": "blocked"}, ["last_tool_failed"]),
    ({"reply_after_failed_execution": True}, ["reply_after_failed_execution"]),
    ({"reply_truncated": True}, ["reply_truncated"]),
])
def test_turn_finished_carries_the_display_warnings(home, task, codes):
    engine, _ = engine_for(home, lambda message, *, progress, **kw: {"text": "x", "turn_events": [], "task": task})
    seen = []
    engine.run_turn("go", ev.EventBus(SESSION, seen.append))
    assert seen[-1]["type"] == "turn_finished" and seen[-1]["warnings"] == codes


def test_unknown_warning_code_is_rejected_by_the_schema():
    event = {"type": "turn_finished", "session": "s", "seq": 1, "at": 1.0, "text": "", "stop": "end_turn",
             "warnings": ["made_up"]}
    with pytest.raises(ev.EventError):
        ev.validate(event)


def test_headless_prints_warnings_to_stderr(home, tmp_path, monkeypatch, capsys):
    from amazonia import cli
    monkeypatch.setattr(egin_runtime, "verified_binary", lambda store: None)
    monkeypatch.setattr(egin_runtime.EginSession, "turn", lambda self, message, *, progress: {
        "text": "ok", "turn_events": [], "task": {"reply_truncated": True}})
    monkeypatch.setattr("sys.argv", ["amazonia", "run", "--state", str(home.store.root), "--session", "warn-run",
                                     "--model", MODEL, "hello"])
    assert cli.main() == 0
    out, err = capsys.readouterr()
    assert "cut off" in err and "cut off" not in out
    assert json.loads(out.splitlines()[-1])["warnings"] == ["reply_truncated"]


# a compaction made while preparing the first step

def test_first_step_compaction_is_emitted_once(home, binary, monkeypatch):  # noqa: F811
    real = egin_runtime.prepare_task

    def compacting(owner, state, message, **kw):
        prepared = real(owner, state, message, **kw)
        state["context_usage"] = {**(state.get("context_usage") or {}), "compactions": 1}
        return prepared

    monkeypatch.setattr(egin_runtime, "prepare_task", compacting)
    script = two_step_script()
    calls = []

    def ping(note: str) -> str:
        """Fixture capability."""
        return "pong"

    def runner(argv, **kwargs):
        calls.append(1)
        return Result(0, json.dumps({"result": script[len(calls) - 1](kwargs["env"], json.loads(kwargs["data"]))}) + "\n", "")

    agent = EginSession(home.store, SESSION, MODEL, "", [ping], runner=runner, local_session=True)
    seen = []
    ChatEngine(home, agent, Actions(home), SESSION).run_turn("please check", ev.EventBus(SESSION, seen.append))
    compacted = [e for e in seen if e["type"] == "compacted"]
    assert len(compacted) == 1 and compacted[0]["compactions"] == 1
    kinds = [e["type"] for e in seen]
    assert kinds.index("compacted") < kinds.index("model_waiting")
