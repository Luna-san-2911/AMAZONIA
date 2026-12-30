"""R40 wave 3: automatic continuation wired into chat, `amazonia run`, ACP and inspect_status."""
from __future__ import annotations

import io
import json
import threading
from contextlib import contextmanager

import pytest

from amazonia import acp, auto_continue as ac, chat, chat_commands, cli, covered_routes, egin_runtime
from amazonia.actions import Actions
from amazonia.continuation_view import slice_usage, step_usage
from amazonia.autonomy import LIMITS, ContinuationLimits, default_limits, set_default
from amazonia.egin_runtime import EginSession, TurnBudgetExhausted
from amazonia.home import Home
from amazonia.storage import Blocked
from r38.conftest import binary, home, remote  # noqa: F401 - fixtures: placeholder Egin binary, Home
from r40.test_r40_acp import Client  # noqa: F401 - scripted ACP client

FREE = "ollama-local:fixture"
PAID = "ollama-cloud:gemma4:31b"
SESSION = "wire-s"


def spent():
    return TurnBudgetExhausted("Egin turn budget exhausted; checkpoint preserved")


class FakeTerminal:
    def __init__(self):
        self.lines = []

    def line(self, text, style=None):
        self.lines.append((text, style))

    def reply(self, text):
        self.lines.append(("REPLY " + text, None))

    def json(self, value):
        self.lines.append((json.dumps(value, default=str), None))

    @contextmanager
    def activity(self, label):
        yield lambda *a, **k: None

    def text(self):
        return "\n".join(t for t, _ in self.lines)


class ScriptedAgent:
    """`turn(None, renew_exhausted=True, progress=...)` pops one scripted outcome per slice."""

    def __init__(self, *outcomes, selection=FREE, on_slice=None):
        self.outcomes, self.selection, self.calls, self.on_slice = list(outcomes), selection, [], on_slice

    def turn(self, message, **kwargs):
        self.calls.append((message, kwargs))
        if self.on_slice:
            self.on_slice(len(self.calls))
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


def done(text="finished"):
    return {"text": text, "turn_events": [], "task": {}}


# -- the cost mapping --------------------------------------------------------------------------

def test_a_declaration_of_sixty_steps_allows_two_slices_of_thirty_and_refuses_three(tmp_path):
    from amazonia.storage import Store
    store = Store(tmp_path)
    covered_routes.declare(store, PAID, max_steps=60, max_hours=2)
    assert ac.allowed(store, PAID, ContinuationLimits(2, 1), steps_per_slice=30)[0] is True
    ok, why = ac.allowed(store, PAID, ContinuationLimits(3, 1), steps_per_slice=30)
    assert not ok and "--max-steps 90" in why and "3 slices of up to 30 steps" in why


def test_declare_command_prints_the_matching_step_count():
    assert "--max-steps 150 " in ac.declare_command(PAID, ContinuationLimits(5, 1))
    assert "--max-steps 5 " in ac.declare_command(PAID, ContinuationLimits(5, 1), 1)


def test_the_loop_stops_with_steps_before_a_slice_that_would_pass_the_declared_cap(tmp_path):
    from amazonia.storage import Store
    store = Store(tmp_path)
    turn_calls = []

    def turn():
        turn_calls.append(1)
        raise spent()

    got = ac.run(turn, ContinuationLimits(9, 1), store=store, session="s", steps_per_slice=30, cap=60)
    assert got == (None, "steps", 2) and len(turn_calls) == 2
    assert step_usage(store, "s") == 60 and slice_usage(store, "s") == 2
    # Steps already used by earlier continuations of the session count too.
    assert ac.run(turn, ContinuationLimits(9, 1), store=store, session="s", steps_per_slice=30, cap=60)[1] == "steps"
    assert len(turn_calls) == 2


def test_a_free_route_has_no_step_cap(tmp_path):
    from amazonia.storage import Store
    assert ac.step_cap(Store(tmp_path), FREE) is None
    assert ac.step_cap(Store(tmp_path), PAID) == 0


# -- chat --------------------------------------------------------------------------------------

@pytest.fixture
def chat_env(home, binary, monkeypatch):  # noqa: F811
    chat_commands.PROCESS_LIMITS.clear()
    monkeypatch.setattr(home, "active_model", FREE, raising=False)
    return home, Actions(home), FakeTerminal()


def test_chat_continues_by_itself_within_the_default_limits_and_shows_one_line_per_slice(chat_env):
    home, actions, terminal = chat_env
    set_default(home.store, ContinuationLimits(5, 1), session=SESSION)
    agent = ScriptedAgent(spent(), spent(), done("the end"))
    chat._budget_spent(home, SESSION, agent, actions, terminal, spent())
    slices = [t for t, style in terminal.lines if t.startswith("Continuing (slice")]
    assert slices == ["Continuing (slice 1 of 5)...", "Continuing (slice 2 of 5)...", "Continuing (slice 3 of 5)..."]
    assert all(style == "dim" for t, style in terminal.lines if t.startswith("Continuing"))
    assert "REPLY the end" in terminal.text()
    assert all(call == (None, {"renew_exhausted": True, "progress": call[1]["progress"]}) for call in agent.calls)
    assert slice_usage(home.store, SESSION) == 3


def test_chat_without_limits_keeps_the_message_and_mentions_continue(chat_env):
    home, actions, terminal = chat_env
    agent = ScriptedAgent()
    chat._budget_spent(home, SESSION, agent, actions, terminal, spent())
    assert agent.calls == [] and "checkpoint preserved" in terminal.text() and "/continue N [HOURS]" in terminal.text()


def test_chat_with_limits_on_an_uncovered_paid_route_does_not_continue_and_names_the_command(chat_env):
    home, actions, terminal = chat_env
    set_default(home.store, ContinuationLimits(2, 1), session=SESSION)
    agent = ScriptedAgent(selection=PAID)
    chat._budget_spent(home, SESSION, agent, actions, terminal, spent())
    assert agent.calls == []
    assert "amazonia covered-route declare " + PAID + " --max-steps 60 --max-hours 1" in terminal.text()


def test_chat_stops_at_the_slice_limit_and_says_so(chat_env):
    home, actions, terminal = chat_env
    set_default(home.store, ContinuationLimits(2, 1), session=SESSION)
    agent = ScriptedAgent(spent(), spent(), spent())
    chat._budget_spent(home, SESSION, agent, actions, terminal, spent())
    assert len(agent.calls) == 2 and "Continuation stopped (slices)" in terminal.text()


def test_chat_stops_at_the_hour_limit(chat_env, monkeypatch):
    home, actions, terminal = chat_env
    set_default(home.store, ContinuationLimits(5, 0.1), session=SESSION)
    now = [1000.0]
    monkeypatch.setattr(ac.time, "time", lambda: now[0])
    agent = ScriptedAgent(spent(), spent(), spent(), on_slice=lambda n: now.__setitem__(0, now[0] + 400))
    chat._budget_spent(home, SESSION, agent, actions, terminal, spent())
    assert len(agent.calls) == 1 and "Continuation stopped (hours)" in terminal.text()


def test_chat_stops_when_a_slice_creates_a_pending_proposal(chat_env):
    home, actions, terminal = chat_env
    set_default(home.store, ContinuationLimits(5, 1), session=SESSION)
    agent = ScriptedAgent(spent(), spent(), on_slice=lambda n: actions.propose(
        "remember", {"project": "coffee", "text": "note"}, SESSION))
    chat._budget_spent(home, SESSION, agent, actions, terminal, spent())
    assert len(agent.calls) == 1 and "Continuation stopped (pending_proposal)" in terminal.text()


def test_chat_stops_when_the_route_stops_being_allowed(chat_env):
    home, actions, terminal = chat_env
    covered_routes.declare(home.store, PAID, max_steps=30, max_hours=1)
    set_default(home.store, ContinuationLimits(1, 1), session=SESSION)
    agent = ScriptedAgent(spent(), spent(), selection=PAID, on_slice=lambda n: covered_routes.revoke(home.store, PAID))
    chat._budget_spent(home, SESSION, agent, actions, terminal, spent())
    assert len(agent.calls) == 1  # limits allow one slice; the loop ends on slices, never past the route
    covered_routes.declare(home.store, PAID, max_steps=60, max_hours=1)
    set_default(home.store, ContinuationLimits(2, 1), session="wire-s2")
    agent = ScriptedAgent(spent(), spent(), selection=PAID, on_slice=lambda n: covered_routes.revoke(home.store, PAID))
    chat._budget_spent(home, "wire-s2", agent, actions, terminal, spent())
    assert len(agent.calls) == 1 and "Continuation stopped (route)" in terminal.text()


def test_chat_stops_on_blocked_and_never_retries(chat_env):
    home, actions, terminal = chat_env
    set_default(home.store, ContinuationLimits(5, 1), session=SESSION)
    agent = ScriptedAgent(Blocked("An effect needs reconciliation"), done())
    chat._budget_spent(home, SESSION, agent, actions, terminal, spent())
    assert len(agent.calls) == 1 and "Continuation stopped (blocked)" in terminal.text()


def test_continue_command_runs_now_with_its_limits_and_is_not_persisted(chat_env):
    home, actions, terminal = chat_env
    agent = ScriptedAgent(spent(), done("via command"))
    assert chat_commands._command("/continue 3 2", home, SESSION, "egin", terminal, actions, agent) is True
    assert "REPLY via command" in terminal.text() and "Continuing (slice 2 of 3)..." in terminal.text()
    assert chat_commands.PROCESS_LIMITS[SESSION] == ContinuationLimits(3, 2.0)
    assert default_limits(home.store, SESSION) is None  # chat-typed limits never reach the store
    assert list(home.store.items(LIMITS)) == []
    # Later budget stops in this process continue with them; a new process knows nothing of them.
    later = FakeTerminal()
    again = ScriptedAgent(done("again"))
    chat._budget_spent(home, SESSION, again, actions, later, spent())
    assert "REPLY again" in later.text()
    chat_commands.PROCESS_LIMITS.clear()
    assert chat_commands.active_limits(home, SESSION) is None


def test_continue_command_refuses_bad_arguments_and_is_listed_in_help(chat_env):
    home, actions, terminal = chat_env
    agent = ScriptedAgent()
    for bad in ("/continue", "/continue x", "/continue 0", "/continue 3 100", "/continue 1 2 3"):
        assert chat_commands._command(bad, home, SESSION, "egin", terminal, actions, agent)
    assert agent.calls == [] and chat_commands.PROCESS_LIMITS == {}
    chat_commands._command("/help", home, SESSION, "egin", terminal, actions, agent)
    assert "/continue N [HOURS]" in terminal.text()


# -- headless ----------------------------------------------------------------------------------

@pytest.fixture
def state(tmp_path, monkeypatch):
    monkeypatch.setattr(egin_runtime, "verified_binary", lambda store: None)
    monkeypatch.setenv("OLLAMA_API_KEY", "sk-test-only-not-a-real-key")
    monkeypatch.delenv("AMAZONIA_MODEL", raising=False)
    return tmp_path / "state"


def run_cli(state, monkeypatch, capsys, *extra):
    monkeypatch.setattr("sys.argv", ["amazonia", "run", "--state", str(state), "--session", "run-w",
                                     "--model", FREE, *extra, "long task"])
    code = cli.main()
    out, err = capsys.readouterr()
    return code, [json.loads(line) for line in out.splitlines()], err


def fake_turns(monkeypatch, *outcomes):
    queue, calls = list(outcomes), []

    def turn(self, message, *, progress, **kwargs):
        calls.append((message, kwargs))
        outcome = queue.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome

    monkeypatch.setattr(egin_runtime.EginSession, "turn", turn)
    return calls


def test_run_continue_goes_on_after_a_spent_budget_and_exits_zero(state, monkeypatch, capsys):
    calls = fake_turns(monkeypatch, spent(), spent(), done("long done"))
    code, events, err = run_cli(state, monkeypatch, capsys, "--continue", "4", "--hours", "1")
    assert code == 0
    kinds = [e["type"] for e in events]
    assert kinds[0] == "turn_started" and kinds.count("slice_ended") == 3
    assert [e["reason"] for e in events if e["type"] == "slice_ended"] == ["budget", "budget", "done"]
    assert kinds.count("turn_finished") == 1 and "error" not in kinds
    assert kinds[-1] == "turn_finished" and events[-1]["text"] == "long done" and events[-1]["stop"] == "end_turn"
    assert calls[1][0] is None and calls[1][1]["renew_exhausted"] is True


def test_run_continue_exit_codes_when_the_limits_are_spent_blocked_or_pending(state, monkeypatch, capsys):
    fake_turns(monkeypatch, spent(), spent(), spent())
    code, events, err = run_cli(state, monkeypatch, capsys, "--continue", "2")
    assert code == 3 and "continuation stopped (slices)" in err

    fake_turns(monkeypatch, spent(), Blocked("reconcile first"))
    code, events, err = run_cli(state, monkeypatch, capsys, "--continue", "3")
    assert code == 1 and "blocked" in err

    def propose(self, message, *, progress, **kwargs):
        if message:
            raise spent()
        Actions(Home(state, state.parent / "vault")).propose("remember", {"project": "coffee", "text": "n"}, "run-w")
        raise spent()

    monkeypatch.setattr(egin_runtime.EginSession, "turn", propose)
    code, events, err = run_cli(state, monkeypatch, capsys, "--continue", "3")
    assert code == 4 and "continuation stopped (pending_proposal)" in err


def test_run_without_continue_uses_the_default_limits_else_exits_three(state, monkeypatch, capsys):
    fake_turns(monkeypatch, spent())
    code, _, err = run_cli(state, monkeypatch, capsys)
    assert code == 3 and "checkpoint preserved" in err
    from amazonia.storage import Store
    set_default(Store(state), ContinuationLimits(3, 1), all_sessions=True)
    fake_turns(monkeypatch, spent(), done("default limits"))
    code, events, err = run_cli(state, monkeypatch, capsys)
    assert code == 0 and events[-1]["text"] == "default limits"


def test_run_continue_on_an_uncovered_paid_route_does_not_continue(state, monkeypatch, capsys):
    calls = fake_turns(monkeypatch, spent())
    monkeypatch.setattr("sys.argv", ["amazonia", "run", "--state", str(state), "--session", "run-w",
                                     "--model", PAID, "--continue", "2", "long task"])
    assert cli.main() == 3
    assert len(calls) == 1 and "amazonia covered-route declare" in capsys.readouterr().err


# -- ACP ---------------------------------------------------------------------------------------

@pytest.fixture
def agents():
    return []


@pytest.fixture
def make_client(home, binary, agents):  # noqa: F811
    clients = []

    def build():
        def make_agent(home_, egin_session, model, sid, actions):
            agent = EginSession(home_.store, egin_session, model, "", [], local_session=True)
            agents.append(agent)
            return agent

        clients.append(Client(home, make_agent))
        return clients[-1]

    yield build
    for client in clients:
        client.close()


def texts(client):
    return [u["content"]["text"] for u in client.updates if u["sessionUpdate"] == "agent_message_chunk"]


def test_acp_continues_with_the_default_limits_and_streams_the_final_reply(home, make_client, agents):
    set_default(home.store, ContinuationLimits(4, 1), all_sessions=True)
    client = make_client()
    sid = client.new_session()
    queue = [spent(), spent(), done("acp finished")]

    def turn(message, *, progress, **kw):
        outcome = queue.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome

    agents[0].turn = turn
    assert client.prompt(sid, "long")["result"]["stopReason"] == "end_turn"
    assert "acp finished" in texts(client) and queue == []
    assert slice_usage(home.store, sid) == 2


def test_acp_cancel_between_slices_stops_the_continuation(home, make_client, agents):
    set_default(home.store, ContinuationLimits(10, 1), all_sessions=True)
    client = make_client()
    sid = client.new_session()
    first_slice_done, release, calls = threading.Event(), threading.Event(), []

    def turn(message, *, progress, **kw):
        calls.append(message)
        if len(calls) == 1:
            raise spent()
        first_slice_done.set()
        release.wait(10)
        raise spent()

    agents[0].turn = turn
    result = {}
    worker = threading.Thread(target=lambda: result.update(client.prompt(sid, "long")), daemon=True)
    worker.start()
    assert first_slice_done.wait(10)
    client.send({"method": "session/cancel", "params": {"sessionId": sid}})
    release.set()
    worker.join(15)
    assert result["result"]["stopReason"] == "cancelled" and len(calls) == 2


def test_acp_without_limits_ends_max_turn_requests_and_names_the_terminal_commands(make_client, agents):
    client = make_client()
    sid = client.new_session()

    def turn(message, *, progress, **kw):
        raise spent()

    agents[0].turn = turn
    assert client.prompt(sid, "long")["result"]["stopReason"] == "max_turn_requests"
    note = texts(client)[-1]
    assert "checkpoint preserved" in note and "amazonia autonomy continue --slices" in note
    assert "--all-sessions" in note


def test_acp_on_a_paid_route_names_the_covered_route_command_with_the_step_count(home, make_client, agents):
    client = make_client()
    sid = client.new_session()
    client.server.model = PAID
    set_default(home.store, ContinuationLimits(3, 1), all_sessions=True)

    def turn(message, *, progress, **kw):
        raise spent()

    agents[0].turn = turn
    assert client.prompt(sid, "long")["result"]["stopReason"] == "max_turn_requests"
    assert f"amazonia covered-route declare {PAID} --max-steps 90 --max-hours 1" in texts(client)[-1]


# -- inspect_status ----------------------------------------------------------------------------

def overview(home, session):
    from amazonia.core_tools import create_tools
    tools = {t.__name__: t for t in create_tools(home, Actions(home), session,
                                                      route_status=ac.route_status(home.store, home.active_model))}
    return tools["inspect_status"]("overview")


def test_inspect_status_overview_reports_the_continuation_and_the_ledger(home, binary, monkeypatch):  # noqa: F811
    monkeypatch.setattr(home, "active_model", FREE, raising=False)
    first = overview(home, SESSION)
    assert first["continuation"] is None and isinstance(first["ledger"], dict)
    set_default(home.store, ContinuationLimits(4, 1.5), session=SESSION)
    shown = overview(home, SESSION)["continuation"]
    assert shown == {"slices": 4, "hours": 1.5, "steps_per_slice": 30, "slices_used": 0, "allowed": True,
                     "reason": "free local route"}
    monkeypatch.setattr(home, "active_model", PAID, raising=False)
    shown = overview(home, SESSION)["continuation"]
    assert shown["allowed"] is False and "--max-steps 120" in shown["reason"]
    assert "autonomy" in overview(home, SESSION)  # the R39 mode report is unchanged

