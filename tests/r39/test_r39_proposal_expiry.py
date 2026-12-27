"""F1.5: pending proposals expire (24 h by default, `proposal_expiry_hours` in home-config.json).

Expiry is computed when a proposal is read; the record is never rewritten or deleted.
Approving an expired proposal fails closed; rejecting it still works. A record without
`created_at` has an unknown age: it is shown as "expired (age unknown)" and only reject
is allowed. Only `pending` expires: a started or uncertain proposal never does.
"""
from __future__ import annotations

import json

import pytest

from amazonia import proposal_expiry
from amazonia.actions import Actions
from amazonia.chat_banner import approvals as banner
from amazonia.hub import snapshot
from amazonia.session_attention import flags
from amazonia.storage import digest
from amazonia.tool_errors import ToolError

from r38.conftest import home, remote  # noqa: F401

SESSION = "replay"
NOW = 2_000_000_000.0
HOUR = 3600.0


@pytest.fixture
def clock(monkeypatch):
    now = {"t": NOW}
    monkeypatch.setattr(proposal_expiry, "clock", lambda: now["t"])
    return now


def _put(store, key, *, age=None, status="pending", action="register_project"):
    body = {"action": action, "parameters": {"path": "/x"}, "session": SESSION}
    rec = {"id": key, **body, "fingerprint": digest(body), "status": status}
    if age is not None:
        rec["created_at"] = NOW - age
    store.put("proposals", key, rec)
    return rec


def _approvable(actions, monkeypatch, rec):
    monkeypatch.setattr(Actions, "_finish", lambda self, r, fresh=False: {"ran": r["id"]})
    return actions.execute(rec["id"], SESSION, rec["fingerprint"])


def test_fresh_pending_proposal_can_be_approved(home, clock, monkeypatch):
    actions = Actions(home)
    rec = _put(home.store, "p-fresh", age=HOUR)
    assert [r["id"] for r in actions.pending(SESSION)] == ["p-fresh"]
    assert _approvable(actions, monkeypatch, rec) == {"ran": "p-fresh"}
    assert home.store.get("proposals", "p-fresh")["status"] == "executing"


def test_25h_old_is_refused_shown_expired_and_rejectable(home, clock, monkeypatch):
    actions = Actions(home)
    rec = _put(home.store, "p-old", age=25 * HOUR)
    with pytest.raises(ToolError) as caught:
        _approvable(actions, monkeypatch, rec)
    detail = caught.value.details
    assert detail["code"] == "OPERATION_BLOCKED" and detail["retryable"] is False
    assert detail["state"] == "expired" and "propose it again" in detail["message"]
    stored = home.store.get("proposals", "p-old")
    assert stored["status"] == "pending" and "task" not in stored  # nothing started, record kept
    assert actions.pending(SESSION) == []
    assert [r["status"] for r in actions.recent(SESSION)] == ["expired"]
    assert actions.reject("p-old", SESSION) == {"rejected": "p-old"}
    assert home.store.get("proposals", "p-old")["status"] == "rejected"


def test_configured_expiry(home, clock, monkeypatch):
    (home.store.root / "home-config.json").write_text(json.dumps({"proposal_expiry_hours": 2}))
    actions = Actions(home)
    young = _put(home.store, "p-young", age=HOUR)
    _put(home.store, "p-3h", age=3 * HOUR)
    assert [r["id"] for r in actions.pending(SESSION)] == ["p-young"]
    with pytest.raises(ToolError):
        _approvable(actions, monkeypatch, home.store.get("proposals", "p-3h"))
    assert _approvable(actions, monkeypatch, young) == {"ran": "p-young"}


def test_invalid_config_falls_back_to_default(home, clock):
    (home.store.root / "home-config.json").write_text(json.dumps({"proposal_expiry_hours": "soon"}))
    assert proposal_expiry.window(home.store) == 24 * HOUR


def test_legacy_record_without_timestamp_is_reject_only(home, clock, monkeypatch):
    actions = Actions(home)
    rec = _put(home.store, "p-legacy", age=None)
    with pytest.raises(ToolError) as caught:
        _approvable(actions, monkeypatch, rec)
    assert caught.value.details["state"] == "expired (age unknown)"
    assert actions.pending(SESSION) == []
    assert [r["status"] for r in actions.recent(SESSION)] == ["expired (age unknown)"]
    assert actions.reject("p-legacy", SESSION) == {"rejected": "p-legacy"}


@pytest.mark.parametrize("status", ["needs_reconciliation", "executing", "completed"])
def test_started_records_never_expire(home, clock, status):
    rec = _put(home.store, "p-started", age=1000 * HOUR, status=status)
    assert proposal_expiry.state(home.store, rec) is None
    assert proposal_expiry.shown_status(home.store, rec) == status
    assert [r["status"] for r in Actions(home).recent(SESSION)] == [status]


def test_banner_and_hub_exclude_expired(home, clock):
    _put(home.store, "p-fresh", age=HOUR)
    _put(home.store, "p-old", age=30 * HOUR)
    _put(home.store, "p-legacy", age=None)
    text = banner(home.store, SESSION)[0]
    assert text.startswith("1 pending") and "2 expired" in text
    assert [row["id"] for row in snapshot(home.store)["approvals"]] == ["p-fresh"]


def test_sessions_attention_shows_expired_with_next_command(home, clock):
    _put(home.store, "p-old", age=30 * HOUR)
    _put(home.store, "p-fresh", age=HOUR)
    row = {"id": SESSION, "egin_checkpoint": "cp-" + SESSION, "migration": "current", "active": False}
    found = [f for f in flags(home.store, row) if f["flag"] == "proposal_expired"]
    assert len(found) == 1
    assert "expired" in found[0]["why"] and found[0]["next"] == "reject p-old"


@pytest.mark.parametrize("age, fresh", [(24 * HOUR, True), (24 * HOUR + 1, False)])
def test_the_exact_24h_boundary(home, clock, age, fresh):
    rec = _put(home.store, "p-edge", age=age)
    assert (proposal_expiry.state(home.store, rec) is None) is fresh
    assert [r["id"] for r in Actions(home).pending(SESSION)] == (["p-edge"] if fresh else [])


def test_recent_sorts_a_record_without_a_timestamp_last(home, clock):
    _put(home.store, "p-legacy", age=None)
    _put(home.store, "p-fresh", age=HOUR)
    _put(home.store, "p-older", age=2 * HOUR)
    assert [r["id"] for r in Actions(home).recent(SESSION)] == ["p-fresh", "p-older", "p-legacy"]


class Terminal:
    def __init__(self):
        self.lines = []

    def line(self, text, style=None):
        self.lines.append(text)

    def json(self, value):
        self.lines.append(value)

    def activity(self, _text):
        from contextlib import nullcontext
        return nullcontext()


def _chat(monkeypatch, answer):
    from amazonia import chat_approvals, presentation
    monkeypatch.setattr(presentation, "describe", lambda rec: rec["action"])
    monkeypatch.setattr(Actions, "_finish", lambda self, r, fresh=False: pytest.fail("must not run"))
    monkeypatch.setattr("builtins.input", answer)
    return chat_approvals


def test_chat_refuses_an_expired_proposal_before_the_prompt(home, clock, monkeypatch):
    chat_approvals = _chat(monkeypatch, lambda _p: pytest.fail("no y/N for an expired proposal"))
    _put(home.store, "p-old", age=25 * HOUR)
    with pytest.raises(ToolError) as caught:
        chat_approvals._approve("p-old", home, SESSION, None, Actions(home), Terminal())
    assert caught.value.details["state"] == "expired"
    assert home.store.get("proposals", "p-old")["status"] == "pending"


def test_expiring_while_the_prompt_is_open_runs_nothing(home, clock, monkeypatch):
    def answer(_prompt):
        clock["t"] += 2 * HOUR  # the owner answers y two hours later
        return "y"
    chat_approvals = _chat(monkeypatch, answer)
    monkeypatch.setattr(chat_approvals, "_follow_up_turn", lambda *a: pytest.fail("no model turn"))
    _put(home.store, "p-late", age=23 * HOUR)
    terminal = Terminal()
    chat_approvals._approve("p-late", home, SESSION, None, Actions(home), terminal)
    assert "Proposal p-late expired before it started; nothing ran. Reject it and ask again." in terminal.lines
    stored = home.store.get("proposals", "p-late")
    assert stored["status"] == "pending" and "task" not in stored and "started_at" not in stored


def test_auto_approve_leaves_an_expired_inspection_unchanged(home, clock, monkeypatch):
    from amazonia import autonomy
    from amazonia.local_inspection import auto_approve
    monkeypatch.setattr(autonomy, "local_inspection_grant", lambda store: {"session": SESSION, "digest": "d"})
    monkeypatch.setattr(Actions, "_finish", lambda self, r, fresh=False: pytest.fail("must not run"))
    rec = _put(home.store, "p-inspect", age=25 * HOUR, action="inspect_local")
    before = home.store.get("proposals", "p-inspect")
    assert auto_approve(Actions(home), rec, SESSION) is None
    assert home.store.get("proposals", "p-inspect") == before
