"""A saved proposal whose action no longer exists is refused, readable and rejectable."""
from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from amazonia import approve_cli, home_migration
from amazonia.action_registry import registry
from amazonia.actions import Actions
from amazonia.chat_approvals import review_and_confirm
from amazonia.chat_engine import ChatEngine
from amazonia.core_tools import create_tools
from amazonia.egin_bridge import Capabilities
from amazonia.hub import snapshot
from amazonia.presentation import describe, exact_parameters
from amazonia.proposal_expiry import require_known
from amazonia.storage import Blocked, digest
from amazonia.tool_errors import ToolError
from r38.conftest import binary, home, remote  # noqa: F401 - fixtures
from r40 import test_r40_binding as binding
from r40.test_r40_terminal_approve import _args

SESSION = "removed-chat"
SIGNED = Path(__file__).parents[1] / "r41" / "fixtures" / "signed_proposals.json"


def saved(home, action="retired_example", **fields):
    body = {"action": action, "parameters": {"project": "coffee"}, "session": SESSION}
    rec = {"id": "p-" + digest(body)[:32], **body, "fingerprint": digest(body), "status": "pending",
           "created_at": time.time(), **fields}
    home.store.put("proposals", rec["id"], rec)
    return rec


class Quiet:
    def line(self, *args, **kwargs):
        pass

    json = activity = line


@pytest.fixture
def no_effect(monkeypatch):
    monkeypatch.setattr(Actions, "_dispatch", lambda *a: pytest.fail("a removed action reached dispatch"))
    monkeypatch.setattr("builtins.input", lambda *a: pytest.fail("a removed action reached the y/N"))
    monkeypatch.setattr(approve_cli, "_stdin_is_tty", lambda: True)


@pytest.mark.parametrize("surface", ["chat", "command", "execute", "client"])
def test_approval_is_refused_before_anything_changes(home, no_effect, surface):
    rec = saved(home)
    path = home.store.path("proposals", rec["id"])
    before = path.read_bytes()
    actions = Actions(home)
    with pytest.raises(Blocked) as refused:
        if surface == "chat":
            review_and_confirm(rec["id"], home, SESSION, actions, Quiet())
        elif surface == "command":
            approve_cli.approve_command(_args(rec["id"]), home=home)
        elif surface == "execute":
            actions.execute(rec["id"], SESSION, rec["fingerprint"])
        else:
            ChatEngine(home, None, actions, SESSION).approve(rec["id"], rec["fingerprint"])
    if surface != "client":  # a client may never approve an unknown action: it is sent to the terminal
        assert refused.value.details["next"] == "reject " + rec["id"]
        assert "retired_example" in str(refused.value) and "Nothing was run" in str(refused.value)
    assert path.read_bytes() == before


def test_the_record_can_be_read_and_rejected(home, capsys):
    rec = saved(home)
    actions = Actions(home)
    assert [row["id"] for row in actions.pending(SESSION)] == [rec["id"]]
    assert "retired example" in describe(rec) and exact_parameters(rec)
    assert actions.recent(SESSION)[0]["status"] == "pending"
    assert actions.receipt(rec["id"], SESSION)["status"] == "pending"
    assert approve_cli.approve_command(_args(list=True), home=home) == 0
    assert rec["id"] in capsys.readouterr().out
    assert rec["id"] in json.dumps(snapshot(home.store))
    actions.reject(rec["id"], SESSION)
    assert actions.get(rec["id"], SESSION)["status"] == "rejected"


def test_a_finished_record_still_shows_its_receipt(home):
    rec = saved(home, status="completed", result={"kept": True})
    view = Actions(home).receipt(rec["id"], SESSION)
    assert view["status"] == "completed" and view["result"] == {"kept": True}


def test_every_signed_proposal_is_approvable_exactly_when_its_action_exists():
    known = 0
    for body in json.loads(SIGNED.read_text(encoding="utf-8")).values():
        rec = {**body, "id": "p-1", "status": "pending"}
        if body["action"] in registry().actions:
            require_known(rec)
            known += 1
        else:
            with pytest.raises(ToolError, match=body["action"]):
                require_known(rec)
    assert known


@pytest.mark.parametrize("family", binding.FAMILIES)
def test_a_chat_bound_to_the_r41_specs_is_recognised(home, binary, family):
    """The R39 fixture chat, rebound to the R41 specs: both releases share their prompts."""
    _, key, selection = binding.seed(home.store, family, "settled")
    state = home.store.get("egin_sessions", key)
    row = binding.row_for("R41")
    specs = home_migration.frozen_specs(row.specs)
    prompt = state["messages"][0]["content"].partition(home_migration.MARKER)[0]
    ident = binding.identity(home, selection, binary, key)
    state["binding"] = digest([*ident, prompt, specs])
    assert home_migration.previous_definition(state, ident) is row
    names = [tool["name"] for tool in specs]
    assert names == [t["name"] for t in Capabilities(create_tools(home, Actions(home), "x")).specs]
