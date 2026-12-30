"""`amazonia run` exit codes, JSONL events and the never-approve rule are exercised through cli.main."""
from __future__ import annotations

import io
import json

import pytest

from amazonia import cli, egin_runtime
from amazonia.actions import Actions
from amazonia.egin_runtime import TurnBudgetExhausted
from amazonia.home import Home
from amazonia.storage import Blocked

SESSION = "run-cli"
SECRET = "sk-test-only-not-a-real-key"


@pytest.fixture
def state(tmp_path, monkeypatch):
    monkeypatch.setattr(egin_runtime, "verified_binary", lambda store: None)
    monkeypatch.setenv("OLLAMA_API_KEY", SECRET)
    monkeypatch.delenv("AMAZONIA_MODEL", raising=False)
    return tmp_path / "state"


def run(state, monkeypatch, capsys, *extra, stdin=None):
    argv = ["amazonia", "run", "--state", str(state), "--session", SESSION,
            "--model", "ollama-local:fixture", *extra]
    monkeypatch.setattr("sys.argv", argv)
    if stdin is not None:
        monkeypatch.setattr("sys.stdin", io.StringIO(stdin))
    code = cli.main()
    out, err = capsys.readouterr()
    return code, [json.loads(line) for line in out.splitlines()], err


def fake_turn(monkeypatch, behaviour):
    prompts = []

    def turn(self, message, *, progress):
        prompts.append(message)
        progress("model_waiting", "")
        return behaviour(self, message, progress)

    monkeypatch.setattr(egin_runtime.EginSession, "turn", turn)
    return prompts


def test_done_exits_zero_with_ordered_jsonl_events(state, monkeypatch, capsys):
    prompts = fake_turn(monkeypatch, lambda *a: {"text": "All set", "turn_events": []})
    code, events, err = run(state, monkeypatch, capsys, "How is it going?")
    assert code == 0 and err == ""
    assert [e["type"] for e in events] == ["turn_started", "model_waiting", "turn_finished"]
    assert events[-1]["text"] == "All set" and events[-1]["stop"] == "end_turn"
    assert [e["seq"] for e in events] == sorted(e["seq"] for e in events)
    assert {e["session"] for e in events} == {SESSION}
    assert prompts[0].startswith("How is it going?")


def test_prompt_dash_reads_stdin(state, monkeypatch, capsys):
    prompts = fake_turn(monkeypatch, lambda *a: {"text": "ok", "turn_events": []})
    code, _, _ = run(state, monkeypatch, capsys, "-", stdin="from stdin\n")
    assert code == 0 and prompts[0].startswith("from stdin")


def test_budget_exhausted_exits_three_and_keeps_the_checkpoint_message(state, monkeypatch, capsys):
    def spent(*a):
        raise TurnBudgetExhausted("Egin turn budget exhausted; checkpoint preserved")

    fake_turn(monkeypatch, spent)
    code, events, err = run(state, monkeypatch, capsys, "long task")
    assert code == 3 and "checkpoint preserved" in err
    assert [e["type"] for e in events][-2:] == ["error", "turn_finished"]
    assert events[-1]["stop"] == "budget"


def test_pending_proposal_exits_four_and_is_never_approved(state, monkeypatch, capsys):
    made = {}

    def propose(agent, message, progress):
        home = Home(state, state.parent / "vault")
        made["rec"] = Actions(home).propose("remember", {"project": "coffee", "text": "note"}, SESSION)
        return {"text": "Proposed", "turn_events": []}

    fake_turn(monkeypatch, propose)
    code, events, err = run(state, monkeypatch, capsys, "remember this")
    proposals = [e for e in events if e["type"] == "proposal"]
    assert code == 4 and "wait for approval" in err
    assert proposals[0]["id"] == made["rec"]["id"] and proposals[0]["awaiting"] == "terminal"
    assert proposals[0]["fingerprint"] == made["rec"]["fingerprint"]
    assert events[-1]["stop"] == "waiting_approval"
    assert Actions(Home(state, state.parent / "vault")).get(made["rec"]["id"], SESSION)["status"] == "pending"


@pytest.mark.parametrize("failure", [Blocked("Context cannot retain the request"), ValueError("bad"),
                                     RuntimeError("provider exploded")])
def test_other_failures_exit_one(state, monkeypatch, capsys, failure):
    def fail(*a):
        raise failure

    fake_turn(monkeypatch, fail)
    code, events, err = run(state, monkeypatch, capsys, "go")
    assert code == 1 and str(failure) in err
    assert events[-1]["type"] == "turn_finished" and events[-1]["stop"] == "blocked"


def test_empty_prompt_and_missing_model_exit_one_without_a_turn(state, monkeypatch, capsys):
    fake_turn(monkeypatch, lambda *a: pytest.fail("no turn expected"))
    code, events, err = run(state, monkeypatch, capsys, "-", stdin="  \n")
    assert code == 1 and events == [] and "prompt" in err
    monkeypatch.setattr("sys.argv", ["amazonia", "run", "--state", str(state), "--session", SESSION, "hi"])
    monkeypatch.setattr("amazonia.onboarding.load_home", lambda state, model=None: None)
    assert cli.main() == 1
    assert "AMAZONIA_MODEL" in capsys.readouterr().err


def test_session_is_required_and_events_choice_is_jsonl_only(state, monkeypatch, capsys):
    for argv in (["amazonia", "run", "--state", str(state), "hi"],
                 ["amazonia", "run", "--state", str(state), "--session", "s", "--events", "xml", "hi"]):
        monkeypatch.setattr("sys.argv", argv)
        with pytest.raises(SystemExit) as stop:
            cli.main()
        assert stop.value.code == 2
    capsys.readouterr()


def test_credentials_are_never_echoed(state, monkeypatch, capsys):
    def fail(*a):
        raise Blocked("provider refused")

    fake_turn(monkeypatch, fail)
    code, events, err = run(state, monkeypatch, capsys, "go")
    assert SECRET not in err and SECRET not in json.dumps(events)


def test_a_second_run_on_a_busy_session_is_refused(state, monkeypatch, capsys):
    from amazonia.session_registry import open_interactive
    fake_turn(monkeypatch, lambda *a: pytest.fail("no turn expected"))
    home = Home(state, state.parent / "vault")
    with open_interactive(home.store, SESSION, "ollama-local:fixture"):
        code, events, err = run(state, monkeypatch, capsys, "hi")
    assert code == 1 and "already running" in err and events == []
