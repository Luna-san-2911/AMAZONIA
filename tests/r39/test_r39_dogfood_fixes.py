"""F3.4: fixes from the 2026-12-27 dogfood session r39-coder (AMAZONIA coding itself).

Evidence (raw ~/.amazonia, read-only): the cap of 3 auto-runs per user turn was spent on
`read`-class inspect_local calls, so later identical reads went pending with the same
fingerprint and a bare "Proposed only" message; the model re-proposed them. A bare "y" at
the chat prompt went to the model as a new user turn instead of answering the one pending
proposal. Offline only: recording handlers, the scripted Remote, the placeholder Egin binary.
"""
from __future__ import annotations

import time

import pytest

from amazonia import action_dispatch
from amazonia.actions import Actions
from amazonia.class_grants import grant
from amazonia.storage import digest
from amazonia.user_turn import AUTO_RUNS_PER_TURN, auto_runs_left, record_user_turn, take_auto_run

from r38.conftest import binary  # noqa: F401 - fixture

SESSION = "replay"


@pytest.fixture
def granted(home, tmp_path, monkeypatch, binary):  # noqa: F811
    """read + local-write grants; code_task handlers record instead of running."""
    ran = []
    for name in action_dispatch.ACTIONS:
        if name != "inspect_local":
            monkeypatch.setitem(action_dispatch._HANDLERS, name,
                                lambda home, store, action, p: ran.append(action) or {"ok": True})
    monkeypatch.setenv("AMAZONIA_MODEL", "ollama-local:fixture")
    root = tmp_path / "proj"
    (root / "docs").mkdir(parents=True)
    (root / ".git").mkdir()
    (root / "docs" / "SPEC.md").write_bytes(b"# spec\n")
    home.store.put("projects", "proj", {"id": "proj", "path": str(root), "head": "0" * 40})
    grant(home.store, ["read", "local-write"], session=SESSION)
    record_user_turn(home.store, SESSION, "implement the spec")
    return ran


def _propose(core_call, action, parameters):
    failed, out = core_call("propose", {"action": action, "parameters": parameters})
    assert not failed, out
    return out


def _read(core_call, path="docs/SPEC.md"):
    return _propose(core_call, "inspect_local", {"project": "proj", "path": path})


def _code(core_call, n):
    return _propose(core_call, "code_task", {"project": "proj", "task_id": f"t-{n}",
                                             "objective": f"step {n}", "write": True})


# Blocker 1: reads do not spend the per-turn cap; everything else still does.

def test_reads_do_not_count_toward_the_cap(home, core_call, granted):
    for _ in range(AUTO_RUNS_PER_TURN + 2):
        assert _read(core_call)["status"] == "completed"
    assert auto_runs_left(home.store, SESSION) == AUTO_RUNS_PER_TURN
    outs = [_code(core_call, n) for n in range(AUTO_RUNS_PER_TURN + 1)]
    assert [o["status"] for o in outs] == ["completed"] * AUTO_RUNS_PER_TURN + ["pending"]
    assert granted == ["code_task"] * AUTO_RUNS_PER_TURN  # one code_task is one run


def test_take_auto_run_exempts_inspect_local_only(home):
    for _ in range(10):
        assert take_auto_run(home.store, SESSION, "inspect_local")
    for _ in range(AUTO_RUNS_PER_TURN):
        assert take_auto_run(home.store, SESSION, "code_task")
    assert not take_auto_run(home.store, SESSION, "code_task")
    assert not take_auto_run(home.store, SESSION, "test_worktree")
    assert not take_auto_run(home.store, SESSION)  # no action named: counted, fail closed
    assert take_auto_run(home.store, SESSION, "inspect_local")


@pytest.mark.parametrize("action", ["visual_review", "browser_check"])
def test_model_and_browser_reads_still_count(home, action):
    for _ in range(AUTO_RUNS_PER_TURN):
        assert take_auto_run(home.store, SESSION, action)
    assert not take_auto_run(home.store, SESSION, action)


NAVIGATOR = "byok:chat-completions:https://api.navigator.ai.ufl.edu/v1|some-vision-model"


@pytest.mark.parametrize("parameters,auto", [
    ({}, False), ({"model": ""}, False), ({"model": NAVIGATOR}, False),
    ({"model": "openai:gpt-4o"}, False), ({"model": "ollama-local:llava:cloud"}, False),
    ({"model": "ollama-local:llava"}, True)])
def test_visual_review_auto_runs_only_on_a_loopback_model(home, parameters, auto):
    from amazonia.grant_conditions import holds
    home.active_model = "ollama-local:llava"  # never consulted: only the stored model counts
    assert holds(home, home.store, "visual_review", parameters) is auto


def test_code_routes_use_the_stored_model_only(home):
    from amazonia.grant_conditions import holds
    home.active_model = "ollama-local:fixture"
    for action in ("code_task", "investigate_code"):
        assert not holds(home, home.store, action, {})
        assert holds(home, home.store, action, {"model": NAVIGATOR})
        assert not holds(home, home.store, action, {"model": "openai:gpt-4o"})


def test_tainted_turn_gets_the_plain_message(home, core_call, granted):
    from amazonia.user_turn import taint_after_egress
    for n in range(AUTO_RUNS_PER_TURN):
        _code(core_call, n)
    taint_after_egress(home.store, SESSION, "search_literature")
    out = _code(core_call, 9)
    assert out["status"] == "pending"
    assert out["message"] == "Proposed only. Wait for the terminal approval."


# Blocker 3: a capped proposal says why, and names an identical pending one.

def test_capped_proposal_explains_the_limit_and_the_duplicate(home, core_call, granted):
    for n in range(AUTO_RUNS_PER_TURN):
        _code(core_call, n)
    first = _code(core_call, 9)
    again = _code(core_call, 9)
    assert first["status"] == again["status"] == "pending"
    assert first["fingerprint"] == again["fingerprint"]
    assert "automatic runs" in again["message"]
    assert first["id"] in again["message"] and "do not propose it again" in again["message"]


def test_plain_pending_message_is_unchanged_without_a_grant(home, core_call, granted):
    from amazonia.class_grants import revoke
    revoke(home.store)
    out = _code(core_call, 1)
    assert out["status"] == "pending"
    assert out["message"] == "Proposed only. Wait for the terminal approval."


# Blocker 2: only genuine user input starts a user turn.

class _Terminal:
    def __init__(self):
        self.lines = []

    def line(self, text="", style=None):
        self.lines.append(text)

    def json(self, value):
        self.lines.append(value)

    def activity(self, label):
        from contextlib import nullcontext
        return nullcontext(None)


class _Agent:
    def __init__(self):
        self.prompts = []
        self.legacy_focus = self.context_project = self.user_request = self.prior_execution = None

    def turn(self, prompt, **kw):
        self.prompts.append(prompt)
        return {"text": "ok"}


def _pending(home, action, parameters):
    body = {"action": action, "parameters": parameters, "session": SESSION}
    rec = {"id": "p-" + digest(body)[:32], **body, "fingerprint": digest(body),
           "status": "pending", "created_at": time.time()}
    home.store.put("proposals", rec["id"], rec)
    return rec


def test_regression_guard_follow_up_does_not_start_a_user_turn(home, monkeypatch):
    """Regression guard, not a bug fix: the old code already passed this (the data showed
    all 10 recorded turns were typed at the prompt)."""
    from amazonia import chat_approvals
    record_user_turn(home.store, SESSION, "implement the spec")
    for _ in range(AUTO_RUNS_PER_TURN):
        take_auto_run(home.store, SESSION, "code_task")
    before = home.store.get("user_turns", SESSION)
    rec = _pending(home, "inspect_local", {"project": "proj", "path": "x"})
    monkeypatch.setattr(chat_approvals, "_display_turn", lambda *a, **k: None)
    agent = _Agent()
    chat_approvals._follow_up_turn(rec, "A trusted terminal executed proposal x.", home, SESSION,
                                   agent, Actions(home), _Terminal())
    assert agent.prompts  # the model did get the follow-up
    after = home.store.get("user_turns", SESSION)
    assert after["turn"] == before["turn"] and auto_runs_left(home.store, SESSION) == 0


def test_bare_y_answers_the_single_pending_proposal(home, monkeypatch):
    from amazonia import chat_approvals
    _pending(home, "inspect_local", {"project": "proj", "path": "x", "offset": 0})
    asked = []
    monkeypatch.setattr("builtins.input", lambda prompt="": asked.append(prompt) or "n")
    record_user_turn(home.store, SESSION, "implement the spec")
    turn = home.store.get("user_turns", SESSION)["turn"]
    agent, terminal = _Agent(), _Terminal()
    assert chat_approvals._review_input("y", home, SESSION, agent, Actions(home), terminal)
    assert asked and asked[0].startswith("Authorize inspect_local")  # still the y/N
    assert not agent.prompts and home.store.get("user_turns", SESSION)["turn"] == turn


def _review(home, text, monkeypatch, answer="n"):
    from amazonia import chat_approvals
    asked = []
    monkeypatch.setattr("builtins.input", lambda prompt="": asked.append(prompt) or answer)
    agent, terminal = _Agent(), _Terminal()
    handled = chat_approvals._review_input(text, home, SESSION, agent, Actions(home), terminal)
    return handled, asked, terminal, agent


def test_uppercase_y_and_record_shown_before_the_prompt(home, monkeypatch):
    rec = _pending(home, "inspect_local", {"project": "proj", "path": "x", "offset": 0})
    handled, asked, terminal, _ = _review(home, "Y", monkeypatch)
    assert handled and asked == [f"Authorize inspect_local ({rec['id']})? [y/N] "]
    text = "\n".join(map(str, terminal.lines))
    assert "Read only: proj / x" in text and "Exact approval fingerprint: " + rec["fingerprint"] in text
    assert home.store.get("proposals", rec["id"])["status"] == "pending"


def test_y_without_a_pending_proposal_goes_to_the_model(home, monkeypatch):
    handled, asked, _, _ = _review(home, "y", monkeypatch)
    assert not handled and not asked


def test_y_with_two_pending_goes_to_the_model(home, monkeypatch):
    _pending(home, "inspect_local", {"project": "proj", "path": "x", "offset": 0})
    _pending(home, "inspect_local", {"project": "proj", "path": "y", "offset": 0})
    handled, asked, _, _ = _review(home, "y", monkeypatch)
    assert not handled and not asked


def test_y_never_takes_an_archived_chat_proposal(home, monkeypatch):
    from amazonia import session_registry
    rec = _pending(home, "inspect_local", {"project": "proj", "path": "x", "offset": 0})
    monkeypatch.setattr(session_registry, "predecessor_proposals",
                        lambda store, session: {rec["id"]: "old-chat"})
    from amazonia import actions as actions_mod
    real = actions_mod.Actions.pending
    monkeypatch.setattr(actions_mod.Actions, "pending",
                        lambda self, session: [{**r, "archived_chat": "old-chat"} for r in real(self, session)])
    handled, asked, terminal, agent = _review(home, "y", monkeypatch)
    assert handled and not asked and not agent.prompts
    assert any("archived chat" in str(x) for x in terminal.lines)
