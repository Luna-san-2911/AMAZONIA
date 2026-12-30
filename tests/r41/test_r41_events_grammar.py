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
from r41.grammar_fixtures import SESSION, compacting_script, exchange, run_turn, scripted_engine, step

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


def test_a_compaction_before_the_first_step_of_a_turn_is_announced(home, binary):
    """The previous turn ends on large results, so the next one compacts before it runs a step."""
    large = [message for n in range(8) for message in exchange(n, 5000)]
    run_turn(home, [step(large, text="read"), step([m for n in range(8, 16) for m in exchange(n, 5000)],
                                                   status="done", text="read all")])
    before = home.store.get("egin_sessions", SESSION)["context_usage"]["compactions"]
    seen, bus = run_turn(home, [step([], status="done", text="x")], compactions=before)
    kinds = [e["type"] for e in seen]
    assert kinds.index("compacted") < kinds.index("model_waiting")
    assert seen[kinds.index("compacted")]["compactions"] > before
    assert bus.violations == []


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


def capture_bus(seen, buses=None):
    bus_type = ev.EventBus

    def make(session, sink, *, compactions=0):
        bus = bus_type(session, ev.MultiSink(seen.append, sink), strict=True, compactions=compactions)
        if buses is not None:
            buses.append(bus)
        return bus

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


def test_withdrawn_paid_declaration_wins_over_the_zero_cap_and_keeps_its_reason(home, binary, monkeypatch):
    from amazonia import covered_routes
    from amazonia.auto_continue import continue_turn, stop_text
    from amazonia.autonomy import ContinuationLimits
    from r40.test_r40_wire_continue import PAID, ScriptedAgent, spent

    covered_routes.declare(home.store, PAID, max_steps=60, max_hours=1)
    agent = ScriptedAgent(spent(), selection=PAID)
    limits = ContinuationLimits(2, 1)
    seen = []
    bus = ev.EventBus(SESSION, seen.append, strict=True)
    bus.emit("turn_started", text="original turn")
    bus.emit("slice_ended", reason="budget")

    def withdraw():
        covered_routes.revoke(home.store, PAID)
        return ac.allowed(home.store, PAID, limits)

    reply, reason, used = ac.run(
        lambda: agent.turn(None), limits, bus=bus, route=withdraw,
        store=home.store, session=SESSION, cap=ac.step_cap(home.store, PAID))
    assert reply is None and reason == "route" and used == 0
    covered_routes.declare(home.store, PAID, max_steps=60, max_hours=1)
    assert "no covered-route declaration" in stop_text(reason, home.store, PAID, limits)
    assert len(agent.calls) == 0
    bus.emit("turn_finished", text="", stop="budget", warnings=[])
    assert ev.check_order(seen) == [] and bus.violations == []
    assert next(row["message"] for row in seen if row["type"] == "error").startswith(
        "This route is not free and has no covered-route declaration")


def test_headless_paid_route_withdrawal_survives_in_jsonl_and_user_text(tmp_path, monkeypatch, capsys):
    from amazonia import cli, covered_routes, egin_runtime, headless
    from amazonia.storage import Store
    from r40.test_r40_wire_continue import PAID, fake_turns, spent

    store = Store(tmp_path / "paid-withdrawn")
    covered_routes.declare(store, PAID, max_steps=60, max_hours=1)
    monkeypatch.setattr(egin_runtime, "model_settings", lambda model: None)
    monkeypatch.setattr(egin_runtime, "verified_binary", lambda state: None)
    calls = fake_turns(monkeypatch, spent())
    eligible = headless._will_continue

    def elect_then_revoke(home_, session, model, slices, hours):
        assert eligible(home_, session, model, slices, hours)
        covered_routes.revoke(home_.store, model)
        return True

    monkeypatch.setattr(headless, "_will_continue", elect_then_revoke)
    monkeypatch.setattr("sys.argv", ["amazonia", "run", "--state", str(tmp_path / "paid-withdrawn"),
                                     "--session", "paid", "--model", PAID, "--continue", "2", "go"])
    code = cli.main()
    out, err = capsys.readouterr()
    rows = [__import__("json").loads(line) for line in out.splitlines()]
    denial = next(row["message"] for row in rows if row["type"] == "error")
    assert code == 3 and "no covered-route declaration" in denial and denial in err
    assert len(calls) == 1 and ev.check_order(rows) == []
    assert [row["type"] for row in rows].count("turn_finished") == 1


def test_slice_lifecycle_advances_even_when_one_sink_throws(home, binary):
    from amazonia import events
    from amazonia.auto_continue import run
    from r40.test_r40_wire_continue import done, spent

    delivered = []

    def flaky(event):
        if event["type"] == "slice_ended":
            raise OSError("display unplugged")

    bus = events.EventBus(SESSION, events.MultiSink(delivered.append, flaky), strict=True)
    bus.emit("turn_started", text="turn")
    bus.emit("slice_ended", reason="budget")
    run(lambda: (_ for _ in ()).throw(spent()), ContinuationLimits(2, 1), bus=bus,
        store=home.store, session=SESSION)
    run(lambda: done("survived"), ContinuationLimits(2, 1), bus=bus,
        store=home.store, session=SESSION)
    bus.emit("turn_finished", text="survived", stop="end_turn", warnings=[])
    assert bus.errors == 4
    assert [row["reason"] for row in delivered if row["type"] == "slice_ended"] == [
        "budget", "budget", "budget", "done"]
    assert ev.check_order(delivered) == [] and bus.violations == []


def test_headless_continues_when_jsonl_drops_slice_events(home, binary, monkeypatch):
    import io
    from amazonia import headless
    from r40.test_r40_wire_continue import FREE, done, fake_turns, spent

    class DropSlices(io.StringIO):
        def write(self, text):
            if "slice_ended" in text:
                raise OSError("display unplugged")
            return super().write(text)

    calls = fake_turns(monkeypatch, spent(), done("survived"))
    buses = []

    def capture(session, sink):
        bus = ev.EventBus(session, sink, strict=True)
        buses.append(bus)
        return bus

    monkeypatch.setattr(headless, "EventBus", capture)
    out = DropSlices()
    code = headless.run_turn(home, model=FREE, session=SESSION, prompt="go", out=out,
                             err=io.StringIO(), continue_slices=2)
    assert code == 0 and len(calls) == 2 and "survived" in out.getvalue()
    assert len(buses) == 1 and buses[0].errors == 2 and buses[0].violations == []


def test_resumed_oserror_closes_the_slice_without_retrying(home, binary):
    from amazonia.auto_continue import continue_turn
    from r40.test_r40_wire_continue import ScriptedAgent
    from amazonia.autonomy import ContinuationLimits

    agent = ScriptedAgent(OSError("read failure"))
    seen = []
    bus = ev.EventBus(SESSION, seen.append, strict=True)
    bus.emit("turn_started", text="original")
    bus.emit("slice_ended", reason="budget")
    with pytest.raises(OSError, match="read failure"):
        continue_turn(agent, ContinuationLimits(2, 1), store=home.store,
                      session=SESSION, model="ollama-local:fixture", bus=bus)
    bus.emit("turn_finished", text="", stop="blocked", warnings=[])
    assert len(agent.calls) == 1
    assert [row["type"] for row in seen].count("turn_finished") == 1
    assert ev.check_order(seen) == [] and bus.violations == []


def test_explicit_continue_uses_the_saved_compaction_baseline(home, binary, monkeypatch):
    from amazonia import chat_commands
    from amazonia.actions import Actions
    from amazonia.autonomy import ContinuationLimits
    from r40.test_r40_wire_continue import FakeTerminal

    scripted, _ = scripted_engine(home, compacting_script(6)[:-1] + [step([])])
    with pytest.raises(TurnBudgetExhausted):
        scripted.agent.turn("please check", max_steps=7)
    baseline = home.store.get("egin_sessions", SESSION)["context_usage"]["compactions"]
    assert baseline > 0
    resumed, _ = scripted_engine(home, [step([], status="done", text="resumed")])
    seen, buses = [], []
    monkeypatch.setattr(ev, "EventBus", capture_bus(seen, buses))
    monkeypatch.setattr("amazonia.chat_display._display_turn", lambda *a: None)
    assert chat_commands.continue_exhausted(home, SESSION, resumed.agent, Actions(home),
                                             FakeTerminal(), ContinuationLimits(2, 1)) is not None
    assert len(buses) == 1 and buses[0].violations == []
    assert not any(row["type"] == "compacted" for row in seen)
    assert ev.check_order(seen, compactions=baseline) == []
    assert rules(seen) == {"compactions"}


@pytest.mark.parametrize("failure, expected_status, expected_text", [
    ("provider", 429, "The model provider refused the call: HTTP 429, busy. Wait, then continue. Checkpoint preserved."),
    ("tool", None, "A tool was refused"),
])
def test_acp_continuation_provider_and_tool_blocks_keep_distinct_whole_streams(
        home, binary, monkeypatch, failure, expected_status, expected_text):
    from amazonia import acp
    from amazonia.autonomy import ContinuationLimits, set_default
    from amazonia.provider_errors import ProviderRefused
    from r40.test_r40_acp import Client
    from r40.test_r40_wire_continue import ScriptedAgent, spent
    from amazonia.storage import Blocked

    error = (ProviderRefused(expected_text, http_status=429, reason="busy") if failure == "provider"
             else Blocked("tool refused"))
    agent = ScriptedAgent(spent(), error)
    session_events = []
    buses = []
    set_default(home.store, ContinuationLimits(2, 1), all_sessions=True)
    monkeypatch.setattr(acp, "EventBus", capture_bus(session_events, buses))
    client = Client(home, lambda *args: agent)
    try:
        sid = client.new_session()
        reply = client.prompt(sid, "continue this")
    finally:
        client.close()
    messages = [row["content"]["text"] for row in client.updates
                if row.get("sessionUpdate") == "agent_message_chunk"]
    assert reply["result"]["stopReason"] == "max_turn_requests"
    assert any(expected_text in message for message in messages)
    error_event = next(row for row in session_events if row["type"] == "error")
    assert error_event.get("http_status") == expected_status
    assert ev.check_order(session_events) == []
    assert all(bus.violations == [] for bus in buses)
    assert [row["type"] for row in session_events].count("turn_finished") == 1
    assert session_events[-1]["stop"] == "blocked"


@pytest.mark.parametrize("failure, expected_status, expected_text", [
    ("provider", 429, "The model provider refused the call: HTTP 429, busy. Wait, then continue. Checkpoint preserved."),
    ("tool", None, "A tool was refused"),
])
def test_terminal_chat_provider_and_tool_blocks_keep_distinct_whole_streams(
        home, binary, monkeypatch, failure, expected_status, expected_text):
    from amazonia import chat, egin_runtime
    from amazonia.autonomy import ContinuationLimits, set_default
    from amazonia.provider_errors import ProviderRefused
    from amazonia.storage import Blocked
    from r40.test_r40_wire_continue import FakeTerminal, ScriptedAgent, spent

    error = (ProviderRefused(expected_text, http_status=429, reason="busy") if failure == "provider"
             else Blocked("tool refused"))
    agent = ScriptedAgent(spent(), error)
    set_default(home.store, ContinuationLimits(2, 1), session=SESSION)
    monkeypatch.setattr(egin_runtime, "EginSession", lambda *a, **k: agent)
    monkeypatch.setattr(egin_runtime, "model_settings", lambda model: None)
    monkeypatch.setattr(egin_runtime, "verified_binary", lambda store: None)
    monkeypatch.setattr(chat, "create_tools", lambda *a, **k: [])
    monkeypatch.setattr(chat, "_prepare_prompt", lambda *a: ("prompt", None, None))
    monkeypatch.setattr(chat, "_banner", lambda *a, **k: None)
    monkeypatch.setattr(chat, "_acknowledge_behavior", lambda *a: None)
    session_events, buses = [], []
    monkeypatch.setattr(chat, "EventBus", capture_bus(session_events, buses))
    prompts = iter(["go", "/exit"])
    monkeypatch.setattr("builtins.input", lambda *args: next(prompts))
    terminal = FakeTerminal()
    assert chat._chat_owned(home, model="ollama-local:fixture", session=SESSION,
                            egin_session=SESSION, terminal=terminal) == 0
    assert expected_text in terminal.text()
    error_event = next(row for row in session_events if row["type"] == "error")
    assert error_event.get("http_status") == expected_status
    assert ev.check_order(session_events) == []
    assert all(bus.violations == [] for bus in buses)
    assert [row["type"] for row in session_events].count("turn_finished") == 1
    assert session_events[-1]["stop"] == "blocked"


@pytest.mark.parametrize("decision, expected_status", [("allow", "executed"), ("reject", "rejected")])
def test_acp_approval_follow_up_and_standalone_approval_have_complete_streams(
        home, binary, monkeypatch, tmp_path, decision, expected_status):
    from amazonia import acp
    from r40.test_r40_acp import Client, propose_in_turn

    events, buses = [], []
    scripted, _ = scripted_engine(home, [])
    monkeypatch.setattr(acp, "EventBus", capture_bus(events, buses))
    client = Client(home, lambda *args: scripted.agent)
    try:
        sid = client.new_session()
        made, prompts = propose_in_turn(scripted.agent, home, tmp_path, lambda: sid)

        def answer(message):
            kind = "allow_once" if decision == "allow" else "reject_once"
            option = next(row for row in message["params"]["options"] if row["kind"] == kind)
            return {"outcome": {"outcome": "selected", "optionId": option["optionId"]}}

        reply = client.prompt(sid, "register it", answer=answer)
    finally:
        client.close()
    assert reply["result"]["stopReason"] == "end_turn"
    assert len(prompts) == (2 if decision == "allow" else 1)
    final_messages = [row["content"]["text"] for row in client.updates
                      if row.get("sessionUpdate") == "agent_message_chunk"]
    if decision == "allow":
        assert final_messages[-1] == "Follow-up done"
    else:
        assert any("Rejected register_project" in text for text in final_messages)
    approval = [row for row in events if row["type"] == "approval_result"]
    assert len(approval) == 1 and approval[0]["id"] == made["rec"]["id"]
    assert approval[0]["status"] == expected_status
    assert ev.check_order(events) == []
    assert all(bus.violations == [] for bus in buses)
    assert [row["type"] for row in events].count("turn_finished") == (2 if decision == "allow" else 1)


def test_acp_pending_terminal_approval_closes_with_waiting_reason(home, binary, monkeypatch):
    from amazonia import acp
    from amazonia.actions import Actions
    from r40.test_r40_acp import Client
    from r40.test_r40_wire_continue import ScriptedAgent, done

    monkeypatch.setenv("AMAZONIA_ACP_APPROVAL_WAIT", "0.05")
    events, buses = [], []
    agent = ScriptedAgent(done("proposal created"))
    monkeypatch.setattr(acp, "EventBus", capture_bus(events, buses))
    client = Client(home, lambda *args: agent)
    made = {}
    try:
        sid = client.new_session()
        original_turn = agent.turn

        def propose(message, **kwargs):
            made["record"] = Actions(home).propose("remember", {
                "project": "cedar", "text": "keep this note"}, sid)
            return original_turn(message, **kwargs)

        agent.turn = propose
        reply = client.prompt(sid, "save this")
    finally:
        client.close()
    assert reply["result"]["stopReason"] == "end_turn"
    assert made["record"]["status"] == "pending"
    assert ev.check_order(events) == []
    assert all(bus.violations == [] for bus in buses)
    assert [row["type"] for row in events].count("proposal") == 1
    assert [row["type"] for row in events].count("turn_finished") == 1
    assert events[-1]["stop"] == "waiting_approval"
    assert any("Waiting for terminal approval" in row["content"]["text"]
               for row in client.updates if row.get("sessionUpdate") == "agent_message_chunk")


def test_acp_cancelled_turn_has_one_terminal_event(home, binary, monkeypatch):
    import threading
    from amazonia import acp
    from amazonia.storage import Blocked
    from r40.test_r40_acp import Client
    from r40.test_r40_wire_continue import ScriptedAgent

    events, buses = [], []
    client_ref, sid_ref = {}, {}
    agent = ScriptedAgent()

    def cancel_during_turn(message, **kwargs):
        client_ref["client"].send({"method": "session/cancel", "params": {"sessionId": sid_ref["sid"]}})
        for _ in range(100):
            if agent.cancelled():
                raise Blocked("Investigation cancelled before the next model step")
            threading.Event().wait(0.01)
        raise AssertionError("cancel did not reach the ACP session")

    agent.turn = cancel_during_turn
    monkeypatch.setattr(acp, "EventBus", capture_bus(events, buses))
    client = Client(home, lambda *args: agent)
    client_ref["client"] = client
    try:
        sid_ref["sid"] = client.new_session()
        reply = client.prompt(sid_ref["sid"], "cancel this")
    finally:
        client.close()
    assert reply["result"]["stopReason"] == "cancelled"
    assert any("cancelled before the next model step" in row["content"]["text"]
               for row in client.updates if row.get("sessionUpdate") == "agent_message_chunk")
    assert ev.check_order(events) == []
    assert all(bus.violations == [] for bus in buses)
    assert [row["type"] for row in events].count("turn_finished") == 1
    assert events[-1]["stop"] == "blocked"


def test_acp_paid_route_withdrawal_keeps_denial_and_does_not_run_another_slice(home, binary, monkeypatch):
    from amazonia import acp, covered_routes
    from amazonia.autonomy import ContinuationLimits, set_default
    from r40.test_r40_acp import Client, MODEL
    from r40.test_r40_wire_continue import ScriptedAgent, spent

    monkeypatch.setattr(covered_routes, "free_route", lambda selection: False)
    covered_routes.declare(home.store, MODEL, max_steps=60, max_hours=1)
    set_default(home.store, ContinuationLimits(2, 1), all_sessions=True)
    events, buses = [], []
    agent = ScriptedAgent(spent(), selection=MODEL)
    monkeypatch.setattr(acp, "EventBus", capture_bus(events, buses))
    original_continue = acp.AcpServer._continue

    def withdraw_before_continue(server, sess, bus, exc, started):
        covered_routes.revoke(home.store, MODEL)
        return original_continue(server, sess, bus, exc, started)

    monkeypatch.setattr(acp.AcpServer, "_continue", withdraw_before_continue)
    client = Client(home, lambda *args: agent)
    try:
        sid = client.new_session()
        reply = client.prompt(sid, "paid continuation")
    finally:
        client.close()
    messages = [row["content"]["text"] for row in client.updates
                if row.get("sessionUpdate") == "agent_message_chunk"]
    assert reply["result"]["stopReason"] == "max_turn_requests"
    denial = next(row["message"] for row in events if row["type"] == "error")
    assert "no covered-route declaration" in denial and any(denial in text for text in messages)
    assert len(agent.calls) == 1 and ev.check_order(events) == []
    assert all(bus.violations == [] for bus in buses)
    assert [row["type"] for row in events].count("turn_finished") == 1


def test_headless_resumed_oserror_reports_failure_and_finishes_once(tmp_path, monkeypatch, capsys):
    from amazonia import egin_runtime
    from r40.test_r40_wire_continue import fake_turns, run_cli, spent

    monkeypatch.setattr(egin_runtime, "verified_binary", lambda store: None)
    calls = fake_turns(monkeypatch, spent(), OSError("read failure"))
    seen, buses = [], []
    monkeypatch.setattr("amazonia.headless.EventBus", capture_bus(seen, buses))
    code, rows, err = run_cli(tmp_path / "oserror", monkeypatch, capsys, "--continue", "2")
    assert code == 1 and "read failure" in err and len(calls) == 2
    assert ev.check_order(rows) == []
    assert all(bus.violations == [] for bus in buses)
    assert [row["type"] for row in rows].count("turn_finished") == 1
    assert rows[-1]["stop"] == "blocked"


def test_acp_resumed_oserror_preserves_error_and_closes_once(home, binary, monkeypatch):
    from amazonia import acp
    from amazonia.autonomy import ContinuationLimits, set_default
    from r40.test_r40_acp import Client
    from r40.test_r40_wire_continue import ScriptedAgent, spent

    events, buses = [], []
    set_default(home.store, ContinuationLimits(2, 1), all_sessions=True)
    agent = ScriptedAgent(spent(), OSError("read failure"))
    monkeypatch.setattr(acp, "EventBus", capture_bus(events, buses))
    client = Client(home, lambda *args: agent)
    try:
        sid = client.new_session()
        reply = client.prompt(sid, "resume this")
    finally:
        client.close()
    assert reply["result"]["stopReason"] == "max_turn_requests"
    assert ev.check_order(events) == []
    assert all(bus.violations == [] for bus in buses)
    assert any(row["type"] == "error" and "read failure" in row["message"] for row in events)
    assert [row["type"] for row in events].count("turn_finished") == 1
    assert events[-1]["stop"] == "blocked"


def test_terminal_chat_resumed_oserror_preserves_error_and_closes_once(home, binary, monkeypatch):
    from amazonia import chat, events
    from amazonia.actions import Actions
    from amazonia.autonomy import ContinuationLimits, set_default
    from r40.test_r40_wire_continue import FakeTerminal, ScriptedAgent

    set_default(home.store, ContinuationLimits(2, 1), session=SESSION)
    events_seen = []
    bus = events.EventBus(SESSION, events_seen.append, strict=True)
    bus.emit("turn_started", text="original")
    bus.emit("slice_ended", reason="budget")
    agent = ScriptedAgent(OSError("read failure"))
    terminal = FakeTerminal()
    chat._budget_spent(home, SESSION, agent, Actions(home), terminal,
                       TurnBudgetExhausted("checkpoint preserved"), bus=bus)
    assert "read failure" in terminal.text()
    assert ev.check_order(events_seen) == []
    assert [row["type"] for row in events_seen].count("turn_finished") == 1
    assert events_seen[-1]["stop"] == "blocked"
