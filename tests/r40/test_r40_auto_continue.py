"""R40 P4: the continuation policy and loop, and the terminal-only default limits."""
import json
import re
import sys
from argparse import Namespace
from pathlib import Path

import pytest

from amazonia import auto_continue, autonomy, covered_routes
from amazonia.autonomy import continue_cli
from amazonia.auto_continue import allowed, run
from amazonia.continuation_view import slice_usage
from amazonia.autonomy import LIMITS, ContinuationLimits, default_limits, set_default
from amazonia.egin_runtime import TurnBudgetExhausted
from amazonia.events import EventBus
from amazonia.storage import Blocked, Store
from amazonia.task_ledger import ledger
from amazonia.tool_errors import ToolError

FREE = "ollama-local:llama3"
PAID = "ollama-cloud:gemma4:31b"


class Clock:
    def __init__(self):
        self.now = 1_000.0

    def __call__(self):
        return self.now


class Turns:
    """A scripted `turn`: each call pops one outcome (an exception is raised, anything else returned)."""

    def __init__(self, *outcomes, clock=None, tick=0):
        self.outcomes, self.calls, self.clock, self.tick = list(outcomes), 0, clock, tick

    def __call__(self):
        self.calls += 1
        if self.clock:
            self.clock.now += self.tick
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


def budget():
    return TurnBudgetExhausted("slice spent")


def collect():
    events = []
    return EventBus("s", events.append), events


def test_runs_until_done_and_emits_one_slice_ended_and_turn_started_per_slice(tmp_path):
    store, (bus, events) = Store(tmp_path), collect()
    turn = Turns(budget(), budget(), {"text": "all done"})
    reply, reason, used = run(turn, ContinuationLimits(5, 1), bus=bus, store=store, session="s")
    assert (reply, reason, used) == ({"text": "all done"}, "done", 3)
    assert [e["reason"] for e in events if e["type"] == "slice_ended"] == ["budget", "budget", "done"]
    assert [e["type"] for e in events].count("turn_started") == 3
    assert slice_usage(store, "s") == 3


def test_stops_at_the_slice_limit_and_never_exceeds_it(tmp_path):
    turn = Turns(*[budget() for _ in range(10)])
    assert run(turn, ContinuationLimits(3, 1)) == (None, "slices", 3) and turn.calls == 3


def test_stops_at_the_hour_limit_on_the_injected_clock():
    clock = Clock()
    turn = Turns(*[budget() for _ in range(10)], clock=clock, tick=1_800)  # half an hour per slice
    assert run(turn, ContinuationLimits(50, 1), clock=clock) == (None, "hours", 2) and turn.calls == 2


def test_stops_on_a_new_pending_proposal():
    pending = iter([False, True])
    turn = Turns(budget(), budget(), {"text": "unused"})
    assert run(turn, ContinuationLimits(5, 1), pending=lambda: next(pending)) == (None, "pending_proposal", 2)


@pytest.mark.parametrize("error", [Blocked("Uncertain submission; do not submit another job"),
                                   ToolError("OPERATION_BLOCKED", "reconcile first")])
def test_blocked_and_uncertain_effects_stop_without_retrying(error):
    bus, events = collect()
    turn = Turns(budget(), error, {"text": "must not run"})
    assert run(turn, ContinuationLimits(5, 1), bus=bus) == (None, "blocked", 2) and turn.calls == 2
    assert any(e["type"] == "error" for e in events)


def test_unexpected_errors_propagate():
    with pytest.raises(KeyError):
        run(Turns(KeyError("bug")), ContinuationLimits(5, 1))


def test_cancellation_is_checked_before_every_slice():
    flags = iter([False, False, True])
    turn = Turns(budget(), budget(), budget())
    assert run(turn, ContinuationLimits(9, 1), should_stop=lambda: next(flags)) == (None, "cancelled", 2)
    assert run(Turns(), ContinuationLimits(9, 1), should_stop=lambda: True) == (None, "cancelled", 0)


def test_the_route_is_rechecked_every_slice():
    checks = []

    def route():
        checks.append(1)
        return (len(checks) < 3, "the declaration was revoked")

    bus, events = collect()
    turn = Turns(*[budget() for _ in range(5)])
    assert run(turn, ContinuationLimits(9, 1), route=route, bus=bus) == (None, "route", 2)
    assert len(checks) == 3 and turn.calls == 2
    assert any(e["type"] == "error" and "revoked" in e["message"] for e in events)


def test_a_free_local_route_is_allowed_and_a_paid_one_without_a_declaration_names_the_command(tmp_path):
    store, limits = Store(tmp_path), ContinuationLimits(4, 2.5)
    assert allowed(store, FREE, limits)[0] is True
    ok, reason = allowed(store, PAID, limits, steps_per_slice=1)
    assert not ok
    assert f"amazonia covered-route declare {PAID} --max-steps 4 --max-hours 3" in reason


def test_a_paid_route_needs_a_declaration_whose_caps_cover_the_limits(tmp_path):
    store, limits = Store(tmp_path), ContinuationLimits(4, 2)
    covered_routes.declare(store, PAID, max_steps=3, max_hours=2)
    ok, reason = allowed(store, PAID, limits, steps_per_slice=1)
    assert not ok and "below these continuation limits" in reason and "--max-steps 4" in reason
    covered_routes.declare(store, PAID, max_steps=4, max_hours=2)
    assert allowed(store, PAID, limits, steps_per_slice=1)[0] is True
    covered_routes.revoke(store, PAID)
    assert allowed(store, PAID, limits, steps_per_slice=1)[0] is False


def test_a_cloud_tag_on_the_local_daemon_is_not_free(tmp_path):
    assert not allowed(Store(tmp_path), "ollama-local:gpt-oss:120b-cloud", ContinuationLimits(1, 1))[0]


def test_limits_reject_out_of_range_values():
    for slices, hours in [(0, 1), (51, 1), (True, 1), (1.5, 1), (1, 0.05), (1, 24.5), (1, True), (1, "2")]:
        with pytest.raises(ValueError):
            ContinuationLimits(slices, hours)
    assert ContinuationLimits(50, 24) and ContinuationLimits(1, 0.1)


def test_slice_usage_feeds_the_ledger(tmp_path):
    store = Store(tmp_path)
    assert "slices" not in ledger({}, store, "s")
    run(Turns(budget(), {"text": "ok"}), ContinuationLimits(5, 1), store=store, session="s")
    assert slice_usage(store, "s") == 2 and ledger({}, store, "s")["slices"] == 2
    assert slice_usage(store, "other") == 0
    assert ledger({"slices": 7}, store, "s")["slices"] == 7  # a count in the checkpoint wins


def args(**kw):
    return Namespace(**{"slices": None, "hours": None, "revoke": False, "session": None,
                        "all_sessions": False, "days": 30, **kw})


def test_autonomy_continue_set_show_and_revoke(tmp_path, capsys):
    store = Store(tmp_path)
    assert default_limits(store, "chat-a") is None
    assert continue_cli(args(slices=6, hours=2.5, session="chat-a"), store) == 0
    shown = json.loads(capsys.readouterr().out)
    assert shown["continuation"][0]["slices"] == 6 and shown["changed"]["session"] == "chat-a"
    assert default_limits(store, "chat-a") == ContinuationLimits(6, 2.5)
    assert default_limits(store, "chat-b") is None
    assert continue_cli(args(slices=2, hours=1, all_sessions=True), store) == 0
    capsys.readouterr()
    assert default_limits(store, "chat-b") == ContinuationLimits(2, 1)
    assert default_limits(store, "chat-a") == ContinuationLimits(6, 2.5)  # its own record wins
    assert len(autonomy.status(store)["continuation"]) == 2
    assert continue_cli(args(revoke=True, session="chat-a"), store) == 0
    capsys.readouterr()
    assert default_limits(store, "chat-a") == ContinuationLimits(2, 1)
    assert continue_cli(args(revoke=True, all_sessions=True), store) == 0
    assert json.loads(capsys.readouterr().out)["continuation"] == []
    assert default_limits(store, "chat-a") is None


def test_default_limits_expire_and_a_damaged_record_covers_nothing(tmp_path):
    store = Store(tmp_path)
    record = set_default(store, ContinuationLimits(3, 1), session="s", days=2, now=1_000.0)
    assert default_limits(store, "s", now=1_000.0 + 86_400) == ContinuationLimits(3, 1)
    assert default_limits(store, "s", now=record["expires_at"]) is None
    store.put(LIMITS, "s", {**record, "slices": 50})  # edited without the digest
    assert default_limits(store, "s", now=1_001.0) is None


@pytest.mark.parametrize("changes", [dict(slices=0, hours=1), dict(slices=51, hours=1), dict(slices=1, hours=0),
                                     dict(slices=1, hours=25), dict(slices=3), dict(hours=2),
                                     dict(slices=1, hours=1, days=0), dict(slices=1, hours=1, days=91),
                                     dict(slices=1, hours=1, session="a", all_sessions=True),
                                     dict(slices=1, hours=1)])
def test_autonomy_continue_refuses_out_of_range_or_incomplete_values(tmp_path, capsys, changes):
    store = Store(tmp_path)
    assert continue_cli(args(**changes), store) == 2
    assert capsys.readouterr().out.startswith("Refused: ")
    assert list(store.items(LIMITS)) == []


def test_the_effect_table_does_not_affect_continuation_limits(tmp_path, monkeypatch):
    from amazonia import action_effects
    store = Store(tmp_path)
    set_default(store, ContinuationLimits(3, 1), all_sessions=True)
    monkeypatch.setattr(action_effects, "table_digest", lambda: "another table")
    assert default_limits(store, "s") == ContinuationLimits(3, 1)


def test_cli_parser_accepts_the_continue_subcommand(monkeypatch, tmp_path, capsys):
    from amazonia import cli
    monkeypatch.setattr(sys, "argv", ["amazonia", "autonomy", "continue", "--slices", "4", "--hours", "1.5",
                                      "--all-sessions", "--state", str(tmp_path)])
    parsed = cli.parse()
    assert (parsed.operation, parsed.slices, parsed.hours, parsed.all_sessions) == ("continue", 4, 1.5, True)
    assert continue_cli(parsed, Store(Path(tmp_path))) == 0
    assert default_limits(Store(Path(tmp_path)), "x") == ContinuationLimits(4, 1.5)


def test_nothing_the_model_can_call_imports_the_limits_module():
    """Chat and the eight capabilities must never write the limits; only the terminal CLI path does."""
    src = Path(auto_continue.__file__).parent
    pattern = re.compile(r"auto_continue import|import auto_continue|import .*\bauto_continue\b")
    users = {p.name for p in src.glob("*.py") if pattern.search(p.read_text(encoding="utf-8"))}
    assert users <= {"chat.py", "headless.py", "acp.py", "chat_resume.py", "chat_commands.py"}
    # The records are written only by autonomy.continue_cli, reached from cli.py (the terminal).
    writers = {p.name for p in src.glob("*.py") if re.search(r"continue_cli|continuation_limits", p.read_text(encoding="utf-8"))}
    assert writers == {"autonomy.py", "cli.py"}
