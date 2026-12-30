"""R40 W3-2: approval source in receipts, follow-up wording, and `amazonia approve`."""
from __future__ import annotations

import argparse
import io
import time

import pytest

from amazonia import approve_cli, chat_engine
from amazonia.actions import Actions
from amazonia.chat_engine import ChatEngine
from amazonia.storage import Blocked, digest
from r38.conftest import home, remote  # noqa: F401 - fixtures

SESSION = "acp-abc123"


@pytest.fixture(autouse=True)
def _dispatch(monkeypatch):
    calls = []
    monkeypatch.setattr(Actions, "_dispatch", lambda self, action, p: calls.append(action) or {"done": True})
    return calls


def _pending(home, action="remember", session=SESSION, parameters=None, created=None):
    body = {"action": action, "parameters": parameters or {"x": 1}, "session": session}
    rec = {"id": "p-" + digest(body)[:32], **body, "fingerprint": digest(body),
           "status": "pending", "created_at": created or time.time()}
    home.store.put("proposals", rec["id"], rec)
    return rec


def _args(proposal="", **kw):
    return argparse.Namespace(proposal=proposal, session=kw.get("session", ""), list=kw.get("list", False),
                              state=None)


@pytest.fixture
def tty(monkeypatch):
    monkeypatch.setattr(approve_cli, "_stdin_is_tty", lambda: True)


def test_default_execute_records_terminal(home):
    rec = _pending(home)
    actions = Actions(home)
    actions.execute(rec["id"], SESSION, rec["fingerprint"])
    assert actions.receipt(rec["id"], SESSION)["approved_via"] == "terminal"


@pytest.mark.parametrize("via", ["terminal-cli", "client"])
def test_via_recorded(home, via):
    rec = _pending(home)
    actions = Actions(home)
    actions.execute(rec["id"], SESSION, rec["fingerprint"], approved_via=via)
    assert actions.receipt(rec["id"], SESSION)["approved_via"] == via


def test_grant_default_and_unknown_surface_refused(home):
    rec = _pending(home)
    actions = Actions(home)
    with pytest.raises(Blocked):
        actions.execute(rec["id"], SESSION, rec["fingerprint"], approved_via="model")
    assert actions.get(rec["id"], SESSION)["status"] == "pending"
    actions.execute(rec["id"], SESSION, rec["fingerprint"], approved_under=lambda r: {"grant": "g", "digest": "d"})
    assert actions.receipt(rec["id"], SESSION)["approved_via"] == "grant"


def test_legacy_receipt_reads_terminal_and_pending_has_none(home):
    rec = _pending(home)
    actions = Actions(home)
    assert "approved_via" not in actions.receipt(rec["id"], SESSION)
    actions.execute(rec["id"], SESSION, rec["fingerprint"])
    stored = home.store.get("proposals", rec["id"])
    stored.pop("approved_via")
    home.store.put("proposals", rec["id"], stored)
    assert actions.receipt(rec["id"], SESSION)["approved_via"] == "terminal"


def test_client_approval_goes_through_engine(home):
    rec = _pending(home, action="inspect_local")
    engine = ChatEngine(home, None, Actions(home), SESSION)
    done = engine.execute_approved(rec, rec["id"], via="client")
    assert done.receipt["approved_via"] == "client"


@pytest.mark.parametrize("via,words", [("terminal", "in the terminal "), ("terminal-cli", "amazonia approve"),
                                       ("client", "in the client (ACP)")])
def test_follow_up_names_the_surface(home, via, words):
    rec = _pending(home)
    done = ChatEngine(None, None, Actions(home), SESSION).execute_approved(rec, rec["id"], via=via)
    assert words in done.follow_up and "A trusted terminal executed" not in done.follow_up
    assert "action_history" in done.follow_up


def test_approve_y_executes_once_with_fingerprint(home, tty, monkeypatch, capsys, _dispatch):
    rec = _pending(home)
    monkeypatch.setattr("builtins.input", lambda prompt="": "y")
    assert approve_cli.approve_command(_args(rec["id"]), home=home) == 0
    assert _dispatch == ["remember"]
    out = capsys.readouterr().out
    assert rec["fingerprint"] in out
    assert Actions(home).receipt(rec["id"], SESSION)["approved_via"] == "terminal-cli"
    with pytest.raises(Blocked):  # no longer pending
        approve_cli.approve_command(_args(rec["id"]), home=home)
    assert _dispatch == ["remember"]


def test_approve_n_does_nothing(home, tty, monkeypatch, _dispatch):
    rec = _pending(home)
    monkeypatch.setattr("builtins.input", lambda prompt="": "n")
    assert approve_cli.approve_command(_args(rec["id"]), home=home) == 1
    assert _dispatch == [] and Actions(home).get(rec["id"], SESSION)["status"] == "pending"


def test_non_tty_refused(home, monkeypatch, _dispatch):
    rec = _pending(home)
    monkeypatch.setattr(approve_cli, "_stdin_is_tty", lambda: False)
    monkeypatch.setattr("builtins.input", lambda prompt="": pytest.fail("asked"))
    with pytest.raises(Blocked, match="TTY"):
        approve_cli.approve_command(_args(rec["id"]), home=home)
    assert _dispatch == []


def test_expired_and_unknown_refused(home, tty, monkeypatch, _dispatch):
    from amazonia import proposal_expiry
    rec = _pending(home)
    monkeypatch.setattr("builtins.input", lambda prompt="": pytest.fail("asked"))
    monkeypatch.setattr(proposal_expiry, "require_fresh",
                        lambda store, r: (_ for _ in ()).throw(Blocked("expired")))
    with pytest.raises(Blocked, match="expired"):
        approve_cli.approve_command(_args(rec["id"]), home=home)
    with pytest.raises(Blocked):
        approve_cli.approve_command(_args("p-unknown"), home=home)
    assert _dispatch == []


def test_wrong_session_refused(home, tty, monkeypatch, _dispatch):
    rec = _pending(home)
    monkeypatch.setattr("builtins.input", lambda prompt="": "y")
    with pytest.raises(Exception):
        approve_cli.approve_command(_args(rec["id"], session="other"), home=home)
    assert _dispatch == []


def test_works_while_session_lock_is_held_and_never_calls_a_model(home, tty, monkeypatch, _dispatch):
    from amazonia.session_registry import _exclusive_session
    rec = _pending(home)
    monkeypatch.setattr("builtins.input", lambda prompt="": "y")
    monkeypatch.setattr(chat_engine.ChatEngine, "follow_up_turn",
                        lambda *a, **k: pytest.fail("model turn"))
    with _exclusive_session(home.store, SESSION):  # the ACP/run process owns the session
        assert approve_cli.approve_command(_args(rec["id"]), home=home) == 0
    assert _dispatch == ["remember"]


def test_list_shows_pending_across_sessions(home):
    a = _pending(home, action="remember", session="s-one")
    b = _pending(home, action="inspect_local", session="s-two", parameters={"y": 2})
    out = io.StringIO()
    assert approve_cli.approve_command(_args(list=True), home=home, out=out) == 0
    text = out.getvalue()
    assert a["id"] in text and b["id"] in text
    assert "approver=terminal" in text and "class=" in text
    Actions(home).reject(a["id"], "s-one")
    out = io.StringIO()
    approve_cli.approve_command(_args(list=True), home=home, out=out)
    assert a["id"] not in out.getvalue()
