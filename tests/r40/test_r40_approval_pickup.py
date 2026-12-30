"""R40 W4-1: the process that owns a session picks up a terminal approval and runs the follow-up once."""
from __future__ import annotations

import threading
import time

import pytest

from amazonia import acp, chat, chat_approvals, chat_engine, egin_runtime
from amazonia.actions import Actions
from amazonia.chat_engine import ChatEngine
from amazonia.storage import Blocked
from r38.conftest import binary, home, remote  # noqa: F401 - fixtures
from r40.test_r40_acp import make_client, register_project, agents  # noqa: F401 - fixtures and helpers
from r40.test_r40_wire_continue import FakeTerminal as _Terminal, done, fake_turns, run_cli, spent, state  # noqa: F401

SESSION = "pick-s"


class FakeTerminal(_Terminal):
    def line(self, text="", style=None):
        super().line(text, style)


@pytest.fixture
def floor(monkeypatch):
    """register_project counts as a floor-class action: only `amazonia approve` may run it."""
    monkeypatch.setattr(chat_engine, "is_floor", lambda name: name == "register_project")


def approve_elsewhere(home, sid, rec):
    """What `amazonia approve` does in its own process: execute with the terminal-cli receipt, no model turn."""
    done_ = ChatEngine(None, None, Actions(home), sid).execute_approved(rec, rec["id"], via="terminal-cli")
    assert done_.status == "executed"
    return done_


class Model:
    """A fake agent: the first turn proposes register_project, every later turn is a follow-up."""

    def __init__(self, home, tmp_path, sid_of, text="Follow-up done"):
        self.home, self.tmp, self.sid_of, self.text = home, tmp_path, sid_of, text
        self.made, self.prompts, self.lock = {}, [], threading.Lock()

    def turn(self, message, *, progress=None, **kw):
        with self.lock:
            self.prompts.append(message)
        if "rec" not in self.made:
            self.made["rec"] = Actions(self.home).propose(
                "register_project", register_project(self.home, self.tmp), self.sid_of())
            return {"text": "Proposed the registration", "turn_events": []}
        return {"text": self.text, "turn_events": []}

    prior_execution = None


def chunks(client):
    return [u["content"]["text"] for u in client.updates if u["sessionUpdate"] == "agent_message_chunk"]


def setup_acp(make_client, agents, home, tmp_path, monkeypatch, wait="20"):
    monkeypatch.setenv("AMAZONIA_ACP_APPROVAL_WAIT", wait)
    client = make_client()
    client.server.approval_poll = 0.05
    sid = client.new_session()
    model = Model(home, tmp_path, lambda: sid)
    agents[0].turn = model.turn
    return client, sid, model


# -- the claim marker --------------------------------------------------------------------------

def test_claim_follow_up_is_won_once_and_leaves_the_fingerprint(home, tmp_path, floor):
    rec = Actions(home).propose("register_project", register_project(home, tmp_path), SESSION)
    actions = Actions(home)
    approve_elsewhere(home, SESSION, rec)
    assert [actions.claim_follow_up(rec["id"], SESSION, s) for s in ("acp", "terminal")] == [True, False]
    stored = actions.get(rec["id"], SESSION)  # still intact: the marker is not part of the fingerprint
    assert stored["followed_up_by"] == "acp" and stored["followed_up_at"] > 0


def test_two_pick_ups_race_and_exactly_one_follow_up_runs(home, tmp_path, floor):
    rec = Actions(home).propose("register_project", register_project(home, tmp_path), SESSION)
    approve_elsewhere(home, SESSION, rec)
    model = Model(home, tmp_path, lambda: SESSION)
    model.made["rec"] = rec
    results, gate = [], threading.Barrier(2)

    def run(surface):
        engine = ChatEngine(home, model, Actions(home), SESSION)
        gate.wait()
        results.append(engine.pick_up(surface=surface))

    threads = [threading.Thread(target=run, args=(s,)) for s in ("acp", "terminal")]
    [t.start() for t in threads]
    [t.join(30) for t in threads]
    assert sorted(len(r) for r in results) == [0, 1]
    assert len(model.prompts) == 1
    assert "amazonia approve" in model.prompts[0] and rec["id"] in model.prompts[0]
    assert ChatEngine(home, model, Actions(home), SESSION).pick_up() == []  # and never again


def test_pick_up_ignores_other_sessions_other_surfaces_and_pending(home, tmp_path, floor):
    actions = Actions(home)
    mine = actions.propose("register_project", register_project(home, tmp_path, "a"), SESSION)
    theirs = actions.propose("register_project", register_project(home, tmp_path, "b"), "other-s")
    client_made = actions.propose("register_project", register_project(home, tmp_path, "c"), SESSION)
    pending = actions.propose("register_project", register_project(home, tmp_path, "d"), SESSION)
    approve_elsewhere(home, SESSION, mine)
    approve_elsewhere(home, "other-s", theirs)
    ChatEngine(None, None, actions, SESSION).execute_approved(client_made, client_made["id"], via="client")
    model = Model(home, tmp_path, lambda: SESSION)
    model.made["rec"] = mine
    picked = ChatEngine(home, model, actions, SESSION).pick_up()
    assert [o.id for o in picked] == [mine["id"]] and picked[0].status == "executed"
    assert actions.get(pending["id"], SESSION)["status"] == "pending"
    assert not actions.get(client_made["id"], SESSION).get("followed_up_by")


def test_a_failed_follow_up_is_reported_and_not_retried(home, tmp_path, floor):
    rec = Actions(home).propose("register_project", register_project(home, tmp_path), SESSION)
    approve_elsewhere(home, SESSION, rec)
    model = Model(home, tmp_path, lambda: SESSION)

    def boom(message, **kw):
        raise RuntimeError("provider exploded")

    model.turn = boom
    engine = ChatEngine(home, model, Actions(home), SESSION)
    picked = engine.pick_up()
    assert len(picked) == 1 and "provider exploded" in picked[0].error
    assert engine.pick_up() == []


# -- ACP -------------------------------------------------------------------------------------

def test_acp_waits_for_the_terminal_then_streams_the_follow_up_once(make_client, agents, home, tmp_path,
                                                                    monkeypatch, floor):
    client, sid, model = setup_acp(make_client, agents, home, tmp_path, monkeypatch)

    def approve_later():
        while "rec" not in model.made:
            time.sleep(0.02)
        time.sleep(0.2)
        approve_elsewhere(home, sid, model.made["rec"])

    threading.Thread(target=approve_later, daemon=True).start()
    reply = client.prompt(sid, "register it", answer=lambda m: pytest.fail("a permission request was sent"),
                          timeout=30)
    assert reply["result"] == {"stopReason": "end_turn"} and not client.requests
    rec = model.made["rec"]
    text = chunks(client)
    assert (f"Waiting for terminal approval: run `amazonia approve {rec['id']}` in a terminal "
            f"(fingerprint {rec['fingerprint'][:12]}).") in text
    assert text.count("Follow-up done") == 1 and len(model.prompts) == 2
    assert "amazonia approve" in model.prompts[1]
    assert Actions(home).get(rec["id"], sid)["followed_up_by"] == "acp"
    assert not any("request_permission" in str(m.get("method")) for m in client.wire.raw)


def test_acp_continues_with_the_proposals_of_the_follow_up(make_client, agents, home, tmp_path, monkeypatch, floor):
    client, sid, model = setup_acp(make_client, agents, home, tmp_path, monkeypatch)
    calls = []

    def turn(message, *, progress=None, **kw):
        calls.append(message)
        if len(calls) == 1:
            model.made["rec"] = Actions(home).propose("register_project", register_project(home, tmp_path), sid)
            return {"text": "first", "turn_events": []}
        if len(calls) == 2:
            model.made["second"] = Actions(home).propose(
                "register_project", register_project(home, tmp_path, "second"), sid)
            return {"text": "second proposal", "turn_events": []}
        return {"text": "all done", "turn_events": []}

    agents[0].turn = turn

    def approve_each():
        for key in ("rec", "second"):
            while key not in model.made:
                time.sleep(0.02)
            time.sleep(0.15)
            approve_elsewhere(home, sid, model.made[key])

    threading.Thread(target=approve_each, daemon=True).start()
    reply = client.prompt(sid, "go", timeout=30)
    assert reply["result"]["stopReason"] == "end_turn" and len(calls) == 3
    assert "all done" in chunks(client)


def test_acp_cancel_while_waiting_leaves_the_proposal_pending(make_client, agents, home, tmp_path, monkeypatch, floor):
    client, sid, model = setup_acp(make_client, agents, home, tmp_path, monkeypatch)

    def cancel_later():
        while "rec" not in model.made:
            time.sleep(0.02)
        time.sleep(0.3)
        client.send({"method": "session/cancel", "params": {"sessionId": sid}})

    threading.Thread(target=cancel_later, daemon=True).start()
    reply = client.prompt(sid, "register it", timeout=30)
    assert reply["result"]["stopReason"] == "cancelled"
    assert Actions(home).get(model.made["rec"]["id"], sid)["status"] == "pending"
    assert len(model.prompts) == 1


def test_acp_timeout_ends_the_turn_with_the_proposal_pending_and_a_note(make_client, agents, home, tmp_path,
                                                                        monkeypatch, floor):
    client, sid, model = setup_acp(make_client, agents, home, tmp_path, monkeypatch, wait="0.3")
    reply = client.prompt(sid, "register it", timeout=30)
    rec = model.made["rec"]
    assert reply["result"] == {"stopReason": "end_turn"}
    assert any("Stopped waiting for terminal approval" in t and rec["id"] in t and "pending" in t
               for t in chunks(client))
    assert Actions(home).get(rec["id"], sid)["status"] == "pending"
    # approved later, the next prompt picks it up before its own turn
    approve_elsewhere(home, sid, rec)
    reply = client.prompt(sid, "and now?", timeout=30)
    assert reply["result"]["stopReason"] == "end_turn"
    assert "amazonia approve" in model.prompts[1] and Actions(home).get(rec["id"], sid)["followed_up_by"] == "acp"


def test_acp_wait_setting_is_clamped(monkeypatch):
    for raw, expected in ((None, 1800.0), ("x", 1800.0), ("-5", 1800.0), ("120", 120.0), ("999999", 86400.0)):
        if raw is None:
            monkeypatch.delenv("AMAZONIA_ACP_APPROVAL_WAIT", raising=False)
        else:
            monkeypatch.setenv("AMAZONIA_ACP_APPROVAL_WAIT", raw)
        assert acp.AcpServer.approval_wait() == expected


def test_acp_rejected_in_the_terminal_says_so_and_ends(make_client, agents, home, tmp_path, monkeypatch, floor):
    client, sid, model = setup_acp(make_client, agents, home, tmp_path, monkeypatch)

    def reject_later():
        while "rec" not in model.made:
            time.sleep(0.02)
        time.sleep(0.2)
        Actions(home).reject(model.made["rec"]["id"], sid)

    threading.Thread(target=reject_later, daemon=True).start()
    reply = client.prompt(sid, "register it", timeout=30)
    assert reply["result"]["stopReason"] == "end_turn" and len(model.prompts) == 1
    assert any("was rejected in the terminal" in t for t in chunks(client))


def test_acp_client_proposal_approved_in_the_terminal_is_picked_up(make_client, agents, home, tmp_path, monkeypatch):
    client, sid, model = setup_acp(make_client, agents, home, tmp_path, monkeypatch)

    def answer(message):
        approve_elsewhere(home, sid, model.made["rec"])  # the owner used the terminal, not the client
        return {"outcome": {"outcome": "selected", "optionId": message["params"]["options"][0]["optionId"]}}

    reply = client.prompt(sid, "register it", answer=answer, timeout=30)
    assert reply["result"]["stopReason"] == "end_turn"
    assert chunks(client).count("Follow-up done") == 1 and len(model.prompts) == 2
    assert Actions(home).get(model.made["rec"]["id"], sid)["followed_up_by"] == "acp"


# -- the terminal chat -----------------------------------------------------------------------

def test_chat_helper_shows_one_dim_line_and_the_follow_up(home, tmp_path, floor):
    rec = Actions(home).propose("register_project", register_project(home, tmp_path), SESSION)
    approve_elsewhere(home, SESSION, rec)
    model = Model(home, tmp_path, lambda: SESSION, text="Chat follow-up")
    model.made["rec"] = rec
    terminal, actions = FakeTerminal(), Actions(home)
    engine = ChatEngine(home, model, actions, SESSION)
    chat_approvals._pick_up(engine, home, SESSION, actions, terminal)
    assert (f"Picked up approval {rec['id']} from the terminal", "dim") in terminal.lines
    assert "Chat follow-up" in terminal.text() and len(model.prompts) == 1
    chat_approvals._pick_up(engine, home, SESSION, actions, terminal)  # nothing more to show
    assert len(model.prompts) == 1 and terminal.text().count("Picked up approval") == 1


def test_chat_picks_up_before_it_reads_the_next_input(home, tmp_path, floor, monkeypatch):
    rec = Actions(home).propose("register_project", register_project(home, tmp_path), SESSION)
    approve_elsewhere(home, SESSION, rec)
    model = Model(home, tmp_path, lambda: SESSION, text="Chat follow-up")
    model.made["rec"] = rec
    monkeypatch.setattr(egin_runtime, "model_settings", lambda m: None)
    monkeypatch.setattr(egin_runtime, "verified_binary", lambda store: None)
    monkeypatch.setattr(egin_runtime, "EginSession", lambda *a, **k: model)
    monkeypatch.setattr(chat, "create_tools", lambda *a, **k: [])
    monkeypatch.setattr(chat, "_banner", lambda *a, **k: None)
    seen = {}

    def read(prompt=""):
        seen["followed_up"] = Actions(home).get(rec["id"], SESSION).get("followed_up_by")
        raise EOFError

    monkeypatch.setattr("builtins.input", read)
    terminal = FakeTerminal()
    assert chat._chat_owned(home, model="ollama-local:fixture", session=SESSION, egin_session="egin",
                            terminal=terminal) == 0
    assert seen["followed_up"] == "terminal" and "Chat follow-up" in terminal.text()


def test_chat_y_n_follow_up_is_claimed_and_not_repeated(home, tmp_path, floor):
    rec = Actions(home).propose("register_project", register_project(home, tmp_path), SESSION)
    actions = Actions(home)
    model = Model(home, tmp_path, lambda: SESSION)
    model.made["rec"] = rec
    terminal = FakeTerminal()
    chat_approvals._follow_up_turn(rec, "go on", home, SESSION, model, actions, terminal)
    chat_approvals._follow_up_turn(rec, "go on", home, SESSION, model, actions, terminal)
    assert len(model.prompts) == 1 and actions.get(rec["id"], SESSION)["followed_up_by"] == "terminal"


# -- headless: one turn_finished per user turn ------------------------------------------------

def test_headless_continuation_emits_a_single_turn_finished(state, monkeypatch, capsys):
    fake_turns(monkeypatch, spent(), done("long done"))
    code, events, err = run_cli(state, monkeypatch, capsys, "--continue", "3", "--hours", "1")
    kinds = [e["type"] for e in events]
    assert code == 0 and kinds.count("turn_finished") == 1 and kinds[-1] == "turn_finished"
    assert kinds[:2] == ["turn_started", "slice_ended"] and events[1]["reason"] == "budget"
    assert "error" not in kinds and events[-1]["stop"] == "end_turn"


def test_headless_stopped_continuation_still_ends_with_one_turn_finished(state, monkeypatch, capsys):
    fake_turns(monkeypatch, spent(), spent(), spent())
    code, events, err = run_cli(state, monkeypatch, capsys, "--continue", "2")
    kinds = [e["type"] for e in events]
    assert code == 3 and kinds.count("turn_finished") == 1 and events[-1]["stop"] == "budget"


def test_headless_without_continuation_keeps_error_and_turn_finished(state, monkeypatch, capsys):
    fake_turns(monkeypatch, spent())
    code, events, err = run_cli(state, monkeypatch, capsys)
    assert code == 3 and [e["type"] for e in events][-2:] == ["error", "turn_finished"]
    assert events[-1]["stop"] == "budget"
