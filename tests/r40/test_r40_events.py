"""R40 P1: the event schema, sinks, and the chat engine driving a real Egin step loop offline."""
from __future__ import annotations

import io
import json
import urllib.request

import pytest

from amazonia import events as ev
from amazonia.action_effects import EFFECT_CLASS, FLOOR, NEVER_AUTO
from amazonia.actions import Actions
from amazonia.chat_engine import ChatEngine, awaiting
from amazonia.core_tools import create_tools
from amazonia.egin_bridge import Capabilities
from amazonia.egin_runtime import EginSession
from amazonia.process import Result
from amazonia.storage import digest
from r38.conftest import binary, home, remote  # noqa: F401 - fixtures: placeholder Egin binary, Home

HOME_SPECS_SHA256 = "0403add18ed35e0d07e0ffd3b5f760eb6937af24f94a84ea5d30c858ec2f8014"
SESSION = "events-chat"
MODEL = "ollama-local:fixture"


def make(kind, **fields):
    return {"type": kind, "session": "s", "seq": 1, "at": 1.0, **fields}


SAMPLES = {
    "turn_started": {}, "model_waiting": {}, "assistant_text": {"text": "hi"},
    "tool_started": {"name": "ping", "arguments": {}},
    "tool_finished": {"name": "ping", "ok": True, "error_code": "", "excerpt": "pong"},
    "step_committed": {"usage": {"input_tokens": 3}}, "context": {"usage": {}},
    "compacted": {}, "proposal": {"id": "p", "action": "remember", "effect_class": "local-write",
                                  "fingerprint": "f", "awaiting": "terminal"},
    "approval_result": {"id": "p", "status": "approved"}, "slice_ended": {"reason": "budget"},
    "turn_finished": {"text": "done", "stop": "end_turn"}, "error": {"message": "boom"},
}


def test_every_event_type_validates_and_the_set_is_closed():
    assert set(SAMPLES) == set(ev.SCHEMA)
    for kind, fields in SAMPLES.items():
        assert ev.validate(make(kind, **fields))


@pytest.mark.parametrize("bad", [
    {"type": "mystery", "session": "s", "seq": 1, "at": 1.0},
    make("assistant_text"),  # missing text
    {**make("turn_started"), "seq": 0},
    {**make("turn_started"), "seq": True},
    make("tool_finished", name="x", ok="yes", error_code="", excerpt=""),
    make("tool_finished", name="x", ok=True, error_code="", excerpt="x" * 601),
    make("proposal", id="p", action="a", effect_class="c", fingerprint="f", awaiting="owner"),
    make("turn_finished", text="", stop="finished"),
    "not a dict",
])
def test_validate_rejects_malformed_events(bad):
    with pytest.raises(ValueError):
        ev.validate(bad)


def test_excerpt_is_bounded_and_accepts_any_result():
    assert len(ev.excerpt({"rows": ["x" * 100] * 50})) <= ev.EXCERPT
    assert ev.excerpt("short") == "short"
    assert len(ev.excerpt(object())) <= ev.EXCERPT


def test_jsonl_sink_writes_one_flushed_line_per_event():
    class Stream(io.StringIO):
        flushes = 0

        def flush(self):
            Stream.flushes += 1

    stream = Stream()
    bus = ev.EventBus("s", ev.JsonlSink(stream))
    bus.emit("turn_started")
    bus.emit("assistant_text", text="café ü")
    lines = stream.getvalue().splitlines()
    assert [json.loads(line)["type"] for line in lines] == ["turn_started", "assistant_text"]
    assert "café" in lines[1] and Stream.flushes == 2


def test_sink_and_validation_errors_are_swallowed_and_counted():
    def broken(event):
        raise RuntimeError("display down")

    seen = []
    bus = ev.EventBus("s", ev.MultiSink(broken, seen.append))
    assert bus.emit("turn_started")["type"] == "turn_started"
    assert len(seen) == 1 and bus.errors == 1  # the working sink still got it
    assert bus.emit("tool_started") is None  # invalid: lacks name and arguments
    assert bus.errors == 2
    alone = ev.EventBus("s", broken)
    assert alone.emit("turn_started") is None and alone.errors == 1


def test_seq_is_monotonic_across_buses_and_every_event_is_complete():
    first, second = ev.EventBus("a"), ev.EventBus("b")
    got = [first.emit("turn_started"), second.emit("turn_started"), first.emit("model_waiting")]
    assert [e["seq"] for e in got] == sorted(e["seq"] for e in got)
    assert len({e["seq"] for e in got}) == 3
    assert all(set(ev.COMMON) <= set(e) for e in got)


def test_emit_event_needs_a_channel_and_never_raises():
    ev.emit_event(lambda phase, name: None, "turn_started")  # a legacy observer: ignored

    class Broken:
        def event(self, kind, **fields):
            raise OSError("x")

    ev.emit_event(Broken(), "turn_started")


def test_terminal_sink_adapts_events_to_the_activity_phases():
    shown = []
    sink = ev.TerminalSink(lambda phase, name: shown.append((phase, name)))
    bus = ev.EventBus("s", sink)
    bus.emit("model_waiting")
    bus.emit("tool_started", name="a", arguments={})
    bus.emit("tool_finished", name="a", ok=True, error_code="", excerpt="")
    bus.emit("tool_finished", name="refused", ok=False, error_code="X", excerpt="")  # never started
    bus.emit("tool_started", name="b", arguments={})
    bus.emit("tool_finished", name="b", ok=False, error_code="X", excerpt="")
    bus.emit("assistant_text", text="ignored by the display")
    assert shown == [("model_waiting", ""), ("tool_started", "a"), ("tool_finished", "a"),
                     ("tool_started", "b"), ("tool_failed", "b")]


def test_specs_digest_is_unchanged(home):
    assert digest(Capabilities(create_tools(home, Actions(home), "binding")).specs) == HOME_SPECS_SHA256


# awaiting: who can approve a proposal

def test_awaiting_floor_and_never_auto_wait_for_the_terminal(home):
    floor = next(a for a, c in EFFECT_CLASS.items() if c in FLOOR and a not in NEVER_AUTO)
    assert awaiting(home, SESSION, {"action": floor}) == "terminal"
    assert awaiting(home, SESSION, {"action": "remember"}) == "terminal"
    assert awaiting(home, SESSION, {"action": "no_such_action"}) == "terminal"


def test_awaiting_plain_non_floor_is_client_and_a_grant_makes_it_auto(home, monkeypatch):
    from amazonia import class_grants, grant_conditions
    plain = next(a for a, c in EFFECT_CLASS.items() if c not in FLOOR and a not in NEVER_AUTO)
    rec = {"action": plain, "parameters": {}}
    assert awaiting(home, SESSION, rec) == "client"
    class_grants.grant(home.store, [EFFECT_CLASS[plain]], session=SESSION, days=1)
    monkeypatch.setattr(grant_conditions, "holds", lambda *a, **k: True)
    assert awaiting(home, SESSION, rec) == "auto"


# the engine over the real step loop

def rpc_call(env, name, arguments):
    request = urllib.request.Request(
        env["AMAZONIA_EGIN_BRIDGE_URL"], headers={"Authorization": "Bearer " + env["AMAZONIA_EGIN_BRIDGE_TOKEN"]},
        data=json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                         "params": {"name": name, "arguments": arguments}}).encode())
    with urllib.request.urlopen(request, timeout=3) as reply:
        return json.load(reply)["result"]


def scripted_agent(home, binary, steps):
    """An EginSession whose fake runner runs `steps` in order; each returns a step result."""
    store, calls = home.store, []

    def ping(note: str) -> str:
        """Fixture capability."""
        return "pong " + note + " " + "z" * 2000

    def runner(argv, **kwargs):
        payload = json.loads(kwargs["data"])
        calls.append(payload)
        result = steps[len(calls) - 1](kwargs["env"], payload)
        return Result(0, json.dumps({"result": result}) + "\n", "")

    return EginSession(store, SESSION, MODEL, "", [ping], runner=runner, local_session=True), calls


def two_step_script():
    def first(env, payload):
        assert not rpc_call(env, "ping", {"note": "one"})["isError"]
        assert rpc_call(env, "ping", {"wrong": 1})["isError"]  # refused before dispatch
        return {"messages": payload["messages"] + [{"role": "user", "content": "go"},
                                                   {"role": "assistant", "content": "checking"}],
                "events": [{"type": "tool_result", "output": "pong"}],
                "stats": {"input_tokens": 10, "output_tokens": 2}, "status": "running"}

    def second(env, payload):
        return {"messages": payload["messages"] + [{"role": "assistant", "content": "all done"}],
                "events": [{"type": "done", "text": "all done"}],
                "stats": {"input_tokens": 25, "output_tokens": 5}, "status": "done"}

    return [first, second]


def collect(home, binary, steps, user="please check"):
    agent, calls = scripted_agent(home, binary, steps)
    engine = ChatEngine(home, agent, Actions(home), SESSION)
    seen = []
    bus = ev.EventBus(SESSION, seen.append)
    outcome = engine.run_turn(user, bus)
    return outcome, seen, bus


def test_engine_turn_emits_the_ordered_event_stream(home, binary):
    outcome, seen, bus = collect(home, binary, two_step_script())
    kinds = [e["type"] for e in seen]
    assert outcome.reply["text"] == "all done" and outcome.stop == "end_turn"
    assert bus.errors == 0
    assert kinds[0] == "turn_started" and kinds[-1] == "turn_finished"
    order = [kinds.index(k) for k in ("model_waiting", "tool_started", "tool_finished",
                                      "assistant_text", "step_committed", "context")]
    assert order == sorted(order)
    assert kinds.count("model_waiting") == 2 and kinds.count("step_committed") == 2
    assert [e["seq"] for e in seen] == sorted(e["seq"] for e in seen)
    assert len({e["seq"] for e in seen}) == len(seen)
    assert [e["text"] for e in seen if e["type"] == "assistant_text"] == ["checking", "all done"]
    final = seen[-1]
    assert final["text"] == "all done" and final["stop"] == "end_turn"
    for event in seen:
        ev.validate(event)


def test_tool_events_carry_arguments_and_bounded_excerpts_only_on_the_event_channel(home, binary):
    _, seen, _ = collect(home, binary, two_step_script())
    started = [e for e in seen if e["type"] == "tool_started"]
    finished = [e for e in seen if e["type"] == "tool_finished"]
    assert started[0]["name"] == "ping" and started[0]["arguments"] == {"note": "one"}
    assert finished[0]["ok"] is True and 0 < len(finished[0]["excerpt"]) <= 600
    refused = finished[1]  # the wrong-argument call: no tool_started, an error code
    assert refused["ok"] is False and refused["error_code"] and len(started) == 1


def test_step_events_carry_usage_deltas_and_context(home, binary):
    _, seen, _ = collect(home, binary, two_step_script())
    committed = [e["usage"] for e in seen if e["type"] == "step_committed"]
    assert committed[0]["input_tokens"] == 10 and committed[1]["input_tokens"] == 15
    context = [e["usage"] for e in seen if e["type"] == "context"]
    assert "limit_tokens" in context[-1] and "utilization_pct" in context[-1]


def test_a_legacy_observer_keeps_the_exact_phase_contract(home, binary):
    """notify_progress observers see only (phase, name); no event channel, no arguments."""
    agent, _ = scripted_agent(home, binary, two_step_script())
    phases = []
    agent.turn("hello", progress=lambda phase, name: phases.append((phase, name)))
    assert phases == [("model_waiting", ""), ("tool_started", "ping"), ("tool_finished", "ping"),
                      ("model_waiting", "")]


def test_a_failing_event_sink_never_fails_the_turn(home, binary):
    agent, _ = scripted_agent(home, binary, two_step_script())
    engine = ChatEngine(home, agent, Actions(home), SESSION)

    def broken(event):
        raise RuntimeError("sink down")

    bus = ev.EventBus(SESSION, broken)
    outcome = engine.run_turn("please check", bus)
    assert outcome.reply["text"] == "all done" and bus.errors > 5


def test_engine_error_emits_error_then_turn_finished_and_reraises(home, binary):
    def fail(env, payload):
        raise AssertionError("never reached")

    agent, _ = scripted_agent(home, binary, [])
    engine = ChatEngine(home, agent, Actions(home), SESSION)
    agent.turn = lambda *a, **k: (_ for _ in ()).throw(ValueError("bad request"))
    seen = []
    with pytest.raises(ValueError):
        engine.run_turn("hello", ev.EventBus(SESSION, seen.append))
    assert [e["type"] for e in seen] == ["turn_started", "error", "turn_finished"]
    assert seen[-1]["stop"] == "blocked" and "bad request" in seen[1]["message"]


def test_engine_reports_budget_stop(home, binary):
    from amazonia.egin_runtime import TurnBudgetExhausted
    agent, _ = scripted_agent(home, binary, [])
    engine = ChatEngine(home, agent, Actions(home), SESSION)

    def spent(*a, **k):
        raise TurnBudgetExhausted("Egin turn budget exhausted; checkpoint preserved")

    agent.turn = spent
    seen = []
    with pytest.raises(TurnBudgetExhausted):
        engine.run_turn("hello", ev.EventBus(SESSION, seen.append))
    assert seen[-1]["stop"] == "budget"


def test_proposals_made_during_a_turn_become_events_and_end_the_turn_waiting(home, binary):
    actions = Actions(home)
    old = actions.propose("remember", {"project": "coffee", "text": "earlier"}, SESSION)
    agent, _ = scripted_agent(home, binary, [])
    engine = ChatEngine(home, agent, actions, SESSION)
    made = {}

    def turn(message, *, progress):
        made["rec"] = actions.propose("remember", {"project": "coffee", "text": "new"}, SESSION)
        return {"text": "proposed", "turn_events": []}

    agent.turn = turn
    seen = []
    outcome = engine.run_turn("remember it", ev.EventBus(SESSION, seen.append))
    proposals = [e for e in seen if e["type"] == "proposal"]
    assert outcome.stop == "waiting_approval"
    assert [p["id"] for p in proposals] == [made["rec"]["id"]]  # the older one is not this turn's
    assert old["id"] not in json.dumps(proposals)
    assert proposals[0]["awaiting"] == "terminal" and proposals[0]["effect_class"] == "local-write"
    assert proposals[0]["fingerprint"] == made["rec"]["fingerprint"]
    assert seen[-1]["type"] == "turn_finished" and seen[-1]["stop"] == "waiting_approval"
