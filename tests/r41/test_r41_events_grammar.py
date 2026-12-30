"""The event grammar is data in events.py; a bus checks every emitted event against it.

Each rule has a proof: the stream that replays a past defect (a missing `compacted`, an extra
`turn_finished`) fails the check, and the same streams without the defect pass.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from amazonia import auto_continue as ac, context_window, egin_step, events as ev, trace
from amazonia.autonomy import ContinuationLimits
from amazonia.storage import Store
from amazonia.egin_runtime import TurnBudgetExhausted
from r38.conftest import binary, home, remote  # noqa: F401 - Home and placeholder-binary fixtures
from r41.grammar_fixtures import SESSION, compacting_script, run_turn, scripted_engine, step

DOC = Path(__file__).resolve().parents[2] / "docs" / "DEPLOYMENT.md"


def ev_(kind, **fields):
    return {"type": kind, "session": "s", "seq": 1, "at": 1.0, **fields}


def rules(events, **options):
    return {rule for rule, _ in ev.check_order(events, **options)}


USER = ev_("turn_started", text="hi")
DONE = ev_("turn_finished", text="ok", stop="end_turn")
STEP = [ev_("model_waiting"), ev_("step_committed", usage={}), ev_("context", usage={"compactions": 0})]


# Engine code emits through `emit_event`, which never lets a display error reach a turn, so a live
# stream is judged by `bus.violations`; `strict()` raises for the events a test emits itself.

def test_the_deployment_event_section_is_the_generated_grammar():
    text = DOC.read_text(encoding="utf-8")
    block = re.search(r"<!-- events-grammar:begin -->\n(.*)\n<!-- events-grammar:end -->", text, re.S)
    assert block and block[1] == ev.render_grammar()
    assert set(re.findall(r"^\| `(\w+)` \|", block[1], re.M)) == set(ev.SCHEMA)


def test_every_rule_has_a_proof_and_every_proof_names_a_rule():
    assert set(PROOFS) == set(ev.RULE_IDS)
    for rule, stream in PROOFS.items():
        assert rule in rules(stream), rule


# -- the streams real turns produce are clean -----------------------------------------------------

def test_a_compacting_turn_on_the_fake_runtime_follows_the_grammar(home, binary):
    with ev.strict():
        seen, bus = run_turn(home, compacting_script(6))
    kinds = [e["type"] for e in seen]
    assert bus.violations == [] and ev.check_order(seen) == []
    assert kinds[0] == "turn_started" and kinds.count("turn_finished") == 1 and kinds[-1] == "turn_finished"
    assert "compacted" in kinds and seen[kinds.index("compacted")]["compactions"] >= 1


def test_a_budget_slice_then_continuation_follows_the_grammar(home, binary):
    engine, _ = scripted_engine(home, [])
    reply = {"text": "finished", "turn_events": []}

    def spent(*a, **k):
        raise TurnBudgetExhausted("Egin turn budget exhausted; checkpoint preserved")

    engine.agent.turn = spent
    seen = []
    with ev.strict():
        bus = ev.EventBus(SESSION, seen.append)
        with pytest.raises(TurnBudgetExhausted):
            engine.run_turn("long task", bus, budget_continues=lambda: True)
        ac.run(lambda: reply, ContinuationLimits(3, 1.0), bus=bus)
        bus.emit("turn_finished", text="finished", stop="end_turn", warnings=[])
    assert [e["type"] for e in seen] == ["turn_started", "slice_ended", "turn_started", "slice_ended", "turn_finished"]
    assert bus.violations == []


def test_a_failed_turn_and_an_approval_without_follow_up_are_valid():
    failed = [USER, ev_("error", message="Blocked: x", http_status=422), ev_("turn_finished", text="", stop="blocked")]
    approval = [ev_("approval_result", id="p", status="rejected"), USER, DONE]
    assert ev.check_order(failed + approval) == []


# -- defects replayed: a missing compacted event and an extra turn_finished ----------------------------

def test_a_missing_compacted_event_fails_the_compactions_rule_on_the_live_stream(home, binary, monkeypatch):
    emit = egin_step.emit_event
    monkeypatch.setattr(egin_step, "emit_event",
                        lambda progress, kind, **fields: None if kind == "compacted" else emit(progress, kind, **fields))
    seen, bus = run_turn(home, compacting_script(6))
    assert "compacted" not in [e["type"] for e in seen]
    assert {rule for rule, _ in bus.violations} == {"compactions"}


def test_a_stream_with_its_compacted_events_removed_fails_and_the_complete_one_passes(home, binary):
    seen, _ = run_turn(home, compacting_script(6))
    assert ev.check_order(seen) == []
    stripped = [e for e in seen if e["type"] != "compacted"]
    assert rules(stripped) == {"compactions"}


def test_a_session_that_already_compacted_starts_from_its_own_count(home, binary):
    run_turn(home, compacting_script(6))
    count = home.store.get("egin_sessions", SESSION)["context_usage"]["compactions"]
    assert count > 0
    seen, bus = run_turn(home, [step([], status="done", text="x")])
    assert bus.violations == []
    assert not any(e["type"] == "compacted" for e in seen)
    late = [USER, ev_("model_waiting"), ev_("step_committed", usage={}), ev_("context", usage={"compactions": 4}), DONE]
    assert rules(late, compactions=3) == {"compactions"} and rules(late, compactions=4) == set()


def test_a_restored_project_uses_its_own_compaction_count(home, binary):
    run_turn(home, [step([], status="done", text="old answer")])
    store = home.store
    state = store.get("egin_sessions", SESSION)
    state["context_project"] = "old"
    store.put("egin_sessions", SESSION, state)
    store.put("context_scopes", context_window._scope_key(SESSION, state, "target"),
              {"messages": state["messages"], "context_usage": {"compactions": 3}})

    engine, _ = scripted_engine(home, [step([], status="done", text="new answer")])

    def prepare(*args):
        engine.agent.context_project = "target"
        return "please check", None, None

    engine.prepare = prepare
    seen = []
    bus = ev.EventBus(SESSION, seen.append, strict=True)
    engine.run_turn("please check", bus)
    assert bus.violations == []
    assert next(event["usage"]["compactions"] for event in seen if event["type"] == "context") == 3
    assert not any(event["type"] == "compacted" for event in seen)


def test_an_extra_turn_finished_after_a_slice_fails_the_grammar():
    """A slice that ends on the budget must not close the turn: the continuation's own
    `turn_finished` would be a second one."""
    old = [USER, ev_("slice_ended", reason="budget"), ev_("error", message="x"),
           ev_("turn_finished", text="", stop="budget"),
           ev_("turn_started"), ev_("slice_ended", reason="done"), DONE]
    assert rules(old) == {"slices"}
    fixed = [USER, ev_("slice_ended", reason="budget"), ev_("turn_started"), ev_("slice_ended", reason="done"), DONE]
    assert ev.check_order(fixed) == []
    assert rules([USER, DONE, DONE]) == {"one-finish"}


def test_truncated_user_and_approval_follow_up_streams_fail():
    assert rules([USER, *STEP]) == {"one-finish"}
    assert rules([ev_("approval_result", id="p", status="executed"), *STEP]) == {"one-finish"}
    assert rules([ev_("approval_result", id="p", status="rejected")]) == set()


def test_extra_terminal_event_is_rejected_on_the_live_stream(home, binary):
    seen, bus = run_turn(home, [step([], status="done", text="x")], strict=True)
    with pytest.raises(ev.GrammarError, match="one-finish"):
        bus.emit("turn_finished", text="", stop="budget")
    assert rules(seen) == {"one-finish"}


def test_the_live_failure_path_emits_one_turn_finished_per_turn(home, binary):
    engine, _ = scripted_engine(home, [])
    engine.agent.turn = lambda *a, **k: (_ for _ in ()).throw(ValueError("bad"))
    with ev.strict():
        bus = ev.EventBus(SESSION)
        with pytest.raises(ValueError):
            engine.run_turn("hello", bus)
    assert bus.violations == []


# -- the bus ---------------------------------------------------------------------------------------

def test_a_bus_records_a_violation_and_still_delivers_the_event():
    seen = []
    bus = ev.EventBus("s", seen.append)
    bus.emit("assistant_text", text="no turn is open")
    assert [e["type"] for e in seen] == ["assistant_text"] and [r for r, _ in bus.violations] == ["opens"]
    assert bus.errors == 0


def test_strict_mode_raises_and_a_bus_can_opt_out():
    with ev.strict():
        with pytest.raises(ev.GrammarError, match="opens"):
            ev.EventBus("s").emit("model_waiting")
        quiet = ev.EventBus("s", strict=False)
        quiet.emit("model_waiting")
    assert quiet.violations
    ev.EventBus("s").emit("model_waiting")  # outside the switch nothing raises


def test_a_field_the_grammar_does_not_list_is_a_violation():
    assert rules([USER, ev_("model_waiting", extra=1), DONE]) == {"fields"}
    assert ev.check_order([USER, ev_("compacted", compactions=1), DONE]) == []


# -- the trace whitelist is the observer's own field list ---------------------------------------------

def observed_fields(tmp_path):
    seen = {}
    state = {"id": "f", "messages": [{"role": "system", "content": "s"}, {"role": "user", "content": "q"}],
             "events": [], "stats": {}, "pending_message": None, "status": "running", "task": {}}
    context_window.prepare_step(Store(tmp_path), "f", state, (32768, 20_000), "fixture", observe=seen)
    return seen


def test_the_observer_reports_exactly_the_fields_the_constant_names(tmp_path):
    assert tuple(observed_fields(tmp_path)) == context_window.OBSERVED
    assert "tier1_clears" in context_window.OBSERVED


def test_trace_reports_a_field_added_to_the_observer_constant_with_no_other_edit(monkeypatch):
    step = {"context": {"tier1_clears": 2, "tier2_demotions": 5, "unlisted": 9}}
    assert trace._logged_row(step, frozenset())["context"] == {"tier1_clears": 2}
    monkeypatch.setattr(context_window, "OBSERVED", (*context_window.OBSERVED, "tier2_demotions"))
    assert trace._logged_row(step, frozenset())["context"] == {"tier1_clears": 2, "tier2_demotions": 5}


# One stream per rule, each breaking exactly that rule (the proofs asserted above).
PROOFS = {
    "opens": [ev_("assistant_text", text="x")],
    "one-finish": [USER, DONE, DONE],
    "slices": [USER, USER],
    "steps": [USER, ev_("step_committed", usage={}), DONE],
    "compactions": [USER, *STEP[:2], ev_("context", usage={"compactions": 2}), DONE],
    "fields": [USER, ev_("model_waiting", extra=1), DONE],
}


def capture_bus(seen):
    bus_type = ev.EventBus

    def make(session, sink):
        return bus_type(session, ev.MultiSink(seen.append, sink), strict=True)

    return make


def test_terminal_chat_reports_a_complete_turn(home, binary, monkeypatch):
    from amazonia import chat, egin_runtime
    from r40.test_r40_wire_continue import FakeTerminal

    seen = []
    scripted, _ = scripted_engine(home, [step([], status="done", text="chat finished")])
    terminal = FakeTerminal()
    prompts = iter(["please check", "/exit"])
    monkeypatch.setattr(egin_runtime, "EginSession", lambda *args, **kwargs: scripted.agent)
    monkeypatch.setattr(chat, "EventBus", capture_bus(seen))
    monkeypatch.setattr(chat, "_banner", lambda *args, **kwargs: None)
    monkeypatch.setattr("builtins.input", lambda *args: next(prompts))
    assert chat._chat_owned(home, model=scripted.agent.selection, session=SESSION,
                            egin_session=SESSION, terminal=terminal) == 0
    assert ev.check_order(seen) == []
    assert seen[-1]["text"] == "chat finished"


def test_terminal_chat_automatic_continuation_shares_one_bus_and_finishes_once(home, binary, monkeypatch):
    from amazonia import chat, egin_runtime
    from amazonia.autonomy import set_default
    from r40.test_r40_wire_continue import FakeTerminal, ScriptedAgent, done, spent

    seen = []
    agent = ScriptedAgent(spent(), done("continued in chat"))
    set_default(home.store, ContinuationLimits(2, 1), session=SESSION)
    monkeypatch.setattr(egin_runtime, "EginSession", lambda *a, **k: agent)
    monkeypatch.setattr(egin_runtime, "model_settings", lambda model: None)
    monkeypatch.setattr(egin_runtime, "verified_binary", lambda store: None)
    monkeypatch.setattr(chat, "create_tools", lambda *a, **k: [])
    monkeypatch.setattr(chat, "_prepare_prompt", lambda *a: ("prompt", None, None))
    monkeypatch.setattr(chat, "_banner", lambda *a, **k: None)
    monkeypatch.setattr(chat, "_acknowledge_behavior", lambda *a: None)
    monkeypatch.setattr(chat, "_display_turn", lambda *a: None)
    monkeypatch.setattr(chat, "EventBus", capture_bus(seen))
    prompts = iter(["long task", "/exit"])
    monkeypatch.setattr("builtins.input", lambda *a: next(prompts))
    assert chat._chat_owned(home, model="ollama-local:fixture", session=SESSION,
                            egin_session=SESSION, terminal=FakeTerminal()) == 0
    assert ev.check_order(seen) == []
    assert [event["type"] for event in seen].count("turn_finished") == 1
    assert seen[-1]["text"] == "continued in chat"


def test_headless_continuation_completes_the_original_turn(tmp_path, monkeypatch, capsys):
    from r40.test_r40_wire_continue import done, fake_turns, run_cli, spent

    from amazonia import egin_runtime

    monkeypatch.setattr(egin_runtime, "verified_binary", lambda store: None)
    fake_turns(monkeypatch, spent(), done("resumed"))
    code, seen, _ = run_cli(tmp_path / "state", monkeypatch, capsys, "--continue", "2")
    assert code == 0 and ev.check_order(seen) == []
    assert seen[-1]["text"] == "resumed"


def test_acp_continuation_completes_the_original_turn(home, binary, monkeypatch):
    from amazonia import acp
    from amazonia.autonomy import set_default
    from r40.test_r40_acp import Client
    from r40.test_r40_wire_continue import done, fake_turns, spent

    seen = []
    scripted, _ = scripted_engine(home, [])
    set_default(home.store, ContinuationLimits(2, 1), all_sessions=True)
    fake_turns(monkeypatch, spent(), done("ACP resumed"))
    monkeypatch.setattr(acp, "EventBus", capture_bus(seen))
    client = Client(home, lambda *args: scripted.agent)
    try:
        session = client.new_session()
        assert client.prompt(session, "please check")["result"]["stopReason"] == "end_turn"
    finally:
        client.close()
    assert ev.check_order(seen) == []
    assert seen[-1]["text"] == "ACP resumed"


def test_headless_route_withdrawal_after_opening_a_slice_closes_once(tmp_path, monkeypatch, capsys):
    from amazonia import auto_continue, egin_runtime
    from r40.test_r40_wire_continue import run_cli, spent

    monkeypatch.setattr(egin_runtime, "verified_binary", lambda store: None)
    monkeypatch.setattr("amazonia.headless._will_continue", lambda *a: True)
    monkeypatch.setattr(auto_continue, "allowed", lambda *a, **k: (False, "route withdrawn"))
    seen = []
    monkeypatch.setattr("amazonia.headless.EventBus", capture_bus(seen))
    monkeypatch.setattr(egin_runtime.EginSession, "turn", lambda *a, **k: (_ for _ in ()).throw(spent()))
    code, events, err = run_cli(tmp_path / "withdrawn", monkeypatch, capsys, "--continue", "2")
    assert code == 3 and "route withdrawn" in err
    assert ev.check_order(seen) == []
    assert [row["type"] for row in seen].count("turn_finished") == 1
    assert seen[-1]["stop"] == "budget"


def test_headless_route_that_appears_after_finished_budget_does_not_reopen_turn(tmp_path, monkeypatch, capsys):
    from amazonia import auto_continue, egin_runtime
    from r40.test_r40_wire_continue import run_cli, spent

    monkeypatch.setattr(egin_runtime, "verified_binary", lambda store: None)
    monkeypatch.setattr("amazonia.headless._will_continue", lambda *a: False)
    monkeypatch.setattr(auto_continue, "allowed", lambda *a, **k: (True, "now covered"))
    seen = []
    monkeypatch.setattr("amazonia.headless.EventBus", capture_bus(seen))
    monkeypatch.setattr(egin_runtime.EginSession, "turn", lambda *a, **k: (_ for _ in ()).throw(spent()))
    code, events, err = run_cli(tmp_path / "covered-late", monkeypatch, capsys, "--continue", "2")
    assert code == 3 and ev.check_order(seen) == []
    assert [row["type"] for row in seen].count("turn_finished") == 1


def test_headless_continuation_provider_refusal_keeps_status_message_and_terminal_event(tmp_path, monkeypatch, capsys):
    from amazonia import egin_runtime
    from amazonia.provider_errors import ProviderRefused
    from r40.test_r40_wire_continue import run_cli, spent

    monkeypatch.setattr(egin_runtime, "verified_binary", lambda store: None)
    message = "The model provider refused the call: HTTP 429, busy. Wait, then continue. Checkpoint preserved."
    refused = ProviderRefused(message, http_status=429, reason="busy")
    from r40.test_r40_wire_continue import fake_turns
    fake_turns(monkeypatch, spent(), refused)
    seen = []
    monkeypatch.setattr("amazonia.headless.EventBus", capture_bus(seen))
    code, events, err = run_cli(tmp_path / "provider-cont", monkeypatch, capsys, "--continue", "2")
    assert code == 1 and message in err
    error = next(row for row in events if row["type"] == "error")
    assert error["http_status"] == 429 and error["message"] == message
    assert [row["type"] for row in events].count("turn_finished") == 1
    assert ev.check_order(events) == []


def test_terminal_explicit_continue_uses_one_strict_logical_turn(home, binary, monkeypatch):
    from amazonia import chat_commands
    from amazonia.actions import Actions
    from r40.test_r40_wire_continue import FakeTerminal, ScriptedAgent, done, spent

    seen = []
    monkeypatch.setattr(ev, "EventBus", capture_bus(seen))
    terminal, actions = FakeTerminal(), Actions(home)
    agent = ScriptedAgent(spent(), done("continued by command"))
    with ev.strict():
        assert chat_commands._command("/continue 2 1", home, SESSION, "egin", terminal, actions, agent)
    assert ev.check_order(seen) == []
    assert [event["type"] for event in seen].count("turn_finished") == 1
    assert seen[-1]["text"] == "continued by command"


def test_acp_exhausted_continuation_limit_closes_the_open_turn(home, binary, monkeypatch):
    from amazonia import acp
    from amazonia.autonomy import set_default
    from r40.test_r40_acp import Client
    from r40.test_r40_wire_continue import spent

    seen = []
    scripted, _ = scripted_engine(home, [])
    set_default(home.store, ContinuationLimits(1, 1), all_sessions=True)
    monkeypatch.setattr(acp, "EventBus", capture_bus(seen))
    client = Client(home, lambda *args: scripted.agent)
    scripted.agent.turn = lambda *a, **k: (_ for _ in ()).throw(spent())
    try:
        session = client.new_session()
        result = client.prompt(session, "long task")
        assert result["result"]["stopReason"] == "max_turn_requests"
    finally:
        client.close()
    assert ev.check_order(seen) == []
    assert [event["type"] for event in seen].count("turn_finished") == 1
    assert seen[-1]["stop"] == "budget"
