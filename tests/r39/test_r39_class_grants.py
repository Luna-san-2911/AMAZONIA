"""F2.2: per-class grants made only in the terminal; the floor always asks.

A granted proposal runs right after `propose` through Actions.execute, with the same
fingerprint and receipt as a terminal y/N, marked `approved_under`. Offline only: the
scripted Remote, recording effect handlers and the placeholder Egin binary.
"""
from __future__ import annotations

import ast
import json
import sys
import time
from pathlib import Path

import pytest

from amazonia import action_dispatch, autonomy, class_grants
from amazonia.actions import Actions
from amazonia.class_grants import GrantRefused, grant
from amazonia.storage import digest
from amazonia.user_turn import record_user_turn

from r38.conftest import binary  # noqa: F401 - fixture

SESSION = "replay"
SRC = Path(__file__).resolve().parents[2] / "src" / "amazonia"
CODE = {"project": "repo-1", "task_id": "fix-1", "objective": "Fix the clamp", "write": True}


@pytest.fixture
def handlers(monkeypatch):
    """Every effect phase records its call; preflight still runs for real."""
    ran = []
    for name in action_dispatch.ACTIONS:
        monkeypatch.setitem(action_dispatch._HANDLERS, name,
                            lambda home, store, action, p: ran.append(action) or {"ok": True})
    return ran


@pytest.fixture
def coding(home, tmp_path, monkeypatch, binary, handlers):  # noqa: F811
    monkeypatch.setenv("AMAZONIA_MODEL", "ollama-local:fixture")
    home.store.put("projects", "repo-1", {"id": "repo-1", "path": str(tmp_path), "head": "0" * 40})
    return handlers


def _code(core_call):
    failed, out = core_call("propose", {"action": "code_task", "parameters": CODE})
    assert not failed, out
    return out


def _pending(home, action, parameters, session=SESSION):
    body = {"action": action, "parameters": parameters, "session": session}
    rec = {"id": "p-" + digest(body)[:32], **body, "fingerprint": digest(body),
           "status": "pending", "created_at": time.time()}
    home.store.put("proposals", rec["id"], rec)
    return rec


def test_granted_local_write_code_task_runs_with_approved_under(home, core_call, coding):
    made = grant(home.store, ["local-write"], session=SESSION)
    out = _code(core_call)
    assert out["status"] == "completed", out
    assert out["approved_under"] == {"grant": "class:local-write", "digest": made["digest"]}
    saved = home.store.get("proposals", out["id"])
    assert saved["approved_under"] == out["approved_under"] and saved["status"] == "completed"
    assert coding == ["code_task"]
    assert Actions(home).receipt(out["id"], SESSION)["approved_under"] == out["approved_under"]


def test_without_a_grant_code_task_stays_pending(home, core_call, coding):
    out = _code(core_call)
    assert out["status"] == "pending" and coding == []
    assert "approved_under" not in home.store.get("proposals", out["id"])


@pytest.mark.parametrize("cls", ["cluster", "cost", "self-change", "publish-credentials", "local-exec"])
def test_floor_classes_are_refused_at_grant_time(home, cls):
    with pytest.raises(GrantRefused, match="floor"):
        grant(home.store, [cls], session=SESSION)
    assert class_grants.active(home.store) == []


def test_cli_refuses_grant_class_cluster(home, monkeypatch, capsys):
    from amazonia import cli
    monkeypatch.setattr(sys, "argv", ["amazonia", "autonomy", "grant", "--class", "cluster",
                                      "--all-sessions", "--state", str(home.store.root)])
    assert cli.main() == 2
    assert "cluster is a floor class and always asks" in capsys.readouterr().out
    assert class_grants.active(home.store) == []


def test_cli_grant_show_revoke_keeps_workspace_behaviour(home, monkeypatch, capsys):
    from amazonia import cli
    base = ["amazonia", "autonomy", "--state", str(home.store.root)]
    monkeypatch.setattr(sys, "argv", base[:2] + ["grant", "--class", "read,local-write",
                                                 "--session", SESSION, "--days", "7"] + base[2:])
    assert cli.main() == 0
    shown = json.loads(capsys.readouterr().out)
    assert shown["mode"] == "supervised"  # the workspace grant is untouched
    assert shown["action_grants"][0]["classes"] == ["local-write", "read"]
    monkeypatch.setattr(sys, "argv", base[:2] + ["grant", "--class", "read", "--days", "91",
                                                 "--all-sessions"] + base[2:])
    assert cli.main() == 2 and "1 to 90" in capsys.readouterr().out
    monkeypatch.setattr(sys, "argv", base[:2] + ["revoke", "--class", "read"] + base[2:])
    assert cli.main() == 0 and json.loads(capsys.readouterr().out)["action_grants"] == []
    monkeypatch.setattr(sys, "argv", base[:2] + ["grant"] + base[2:])  # no --class: workspace autonomy
    assert cli.main() == 0 and json.loads(capsys.readouterr().out)["mode"] == "workspace"


@pytest.mark.parametrize("action", ["submit_campaign", "record_method", "install_software",
                                    "publish_worktree", "start_evolution", "search_literature"])
def test_hand_edited_floor_or_egress_grant_never_auto_runs(home, handlers, action):
    record = {"mode": "class_grant", "id": "g-forged", "classes": [
        "cluster", "self-change", "local-exec", "publish-credentials", "cost", "egress-query"],
        "session": "", "all_sessions": True, "granted_at": time.time(),
        "expires_at": time.time() + 86_400}
    record["digest"] = class_grants._digest(record)  # a valid digest: the floor still holds
    home.store.put(class_grants.COLLECTION, record["id"], record)
    rec = _pending(home, action, {"x": 1})
    assert class_grants.auto_approve(Actions(home), rec, SESSION) is None
    saved = home.store.get("proposals", rec["id"])
    assert saved["status"] == "pending" and "approved_under" not in saved and handlers == []


def test_unknown_action_never_auto_runs(home, handlers):
    for cls in ("read", "local-write", "project-setup", "remote-maintenance", "pause"):
        grant(home.store, [cls], all_sessions=True)
    rec = _pending(home, "not_an_action", {})
    assert class_grants.find(home.store, "not_an_action", SESSION) is None
    assert class_grants.auto_approve(Actions(home), rec, SESSION) is None
    assert home.store.get("proposals", rec["id"])["status"] == "pending" and handlers == []


def test_expired_grant_does_not_apply(home, core_call, coding):
    grant(home.store, ["local-write"], session=SESSION, days=30, now=time.time() - 31 * 86_400)
    assert _code(core_call)["status"] == "pending" and coding == []


def test_grant_for_one_session_does_not_apply_to_another(home, core_call, coding):
    grant(home.store, ["local-write"], session="another-session")
    assert _code(core_call)["status"] == "pending" and coding == []
    grant(home.store, ["local-write"], all_sessions=True)
    assert _code(core_call)["status"] == "completed"


class _Terminal:
    def __init__(self):
        self.lines = []

    def line(self, text="", style=None):
        self.lines.append(text)


@pytest.mark.parametrize("typed", ["/auto", "/auto on", "/auto grant --class read --all-sessions"])
def test_auto_in_chat_installs_nothing(home, monkeypatch, typed):
    from amazonia.chat_commands import _command
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True, raising=False)
    monkeypatch.setattr("builtins.input", lambda prompt="": "read")
    terminal = _Terminal()
    assert _command(typed, home, SESSION, SESSION, terminal, Actions(home), None)
    assert any("amazonia autonomy grant --class" in line for line in terminal.lines)
    assert not (home.store.root / class_grants.COLLECTION).exists()
    _command("/mode", home, SESSION, SESSION, terminal, Actions(home), None)
    assert not (home.store.root / class_grants.COLLECTION).exists()


def test_only_the_cli_reaches_the_grant_writer():
    """No chat, model or Remote module can call class_grants.grant/revoke/cli."""
    writers = {"grant", "revoke", "cli"}
    callers = set()
    for path in SRC.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and (node.module or "").endswith("class_grants"):
                if {a.name for a in node.names} & writers:
                    callers.add(path.name)
            if (isinstance(node, ast.Attribute) and node.attr in writers
                    and isinstance(node.value, ast.Name) and node.value.id == "class_grants"):
                callers.add(path.name)
        if path.name != "class_grants.py" and class_grants.COLLECTION in path.read_text(encoding="utf-8"):
            callers.add(path.name + " (collection)")
    assert callers == {"cli.py"}


def test_egress_query_cannot_be_granted_yet(home):
    with pytest.raises(GrantRefused, match="F2.3"):
        grant(home.store, ["egress-query"], all_sessions=True)
    with pytest.raises(GrantRefused, match="F2.3"):
        grant(home.store, ["read", "egress-query"], all_sessions=True)
    assert class_grants.active(home.store) == []


@pytest.mark.parametrize("text", ["what does the clamp function do?", "save this file",
                                  "keep going", "note the error", "guarda el archivo"])
def test_remember_without_a_user_request_is_refused(home, core_call, handlers, text):
    grant(home.store, ["local-write"], session=SESSION)
    record_user_turn(home.store, SESSION, text)
    failed, error = core_call("propose", {"action": "remember",
                                          "parameters": {"project": "repo-1", "text": "x"}})
    assert failed and error["code"] == "OPERATION_BLOCKED" and handlers == []


@pytest.mark.parametrize("text", ["please remember that the clamp is inclusive",
                                  "keep this in mind", "note this down", "recuerda esto"])
def test_requested_remember_is_never_auto_run(home, core_call, handlers, text):
    grant(home.store, ["local-write"], session=SESSION)
    record_user_turn(home.store, SESSION, text)
    failed, out = core_call("propose", {"action": "remember",
                                        "parameters": {"project": "repo-1", "text": "x"}})
    assert not failed and out["status"] == "pending" and handlers == [], out


@pytest.fixture
def project(home, tmp_path):
    root = tmp_path / "proj"
    (root / "src").mkdir(parents=True)
    (root / ".git").mkdir()
    (root / "src" / "main.py").write_bytes(b"print('hello')\n")
    home.store.put("projects", "proj", {"id": "proj", "path": str(root), "head": "0" * 40})
    return root


def test_existing_inspect_grant_still_works(home, core_call, project):  # a legacy record
    made = autonomy.set_local_inspection(home.store, True, SESSION)
    failed, out = core_call("propose", {"action": "inspect_local",
                                        "parameters": {"project": "proj", "path": "src/main.py"}})
    assert not failed and out["status"] == "completed", out
    assert out["approved_under"] == {"grant": "local_inspection", "digest": made["digest"]}
    assert "local inspection grant" in out["message"]
    autonomy.set_local_inspection(home.store, False)
    grant(home.store, ["read"], session=SESSION)  # the generalised form covers it too
    failed, out = core_call("propose", {"action": "inspect_local",
                                        "parameters": {"project": "proj", "path": "src"}})
    assert out["status"] == "completed" and out["approved_under"]["grant"] == "class:read"


def test_no_grant_data_in_remote_sync(home, core_call, remote, tmp_path):
    made = grant(home.store, ["remote-maintenance", "read", "local-write"], all_sessions=True)
    home.store.put("projects", "repo-1", {"id": "repo-1", "path": str(tmp_path), "head": "0" * 40})
    remote.replies["knowledge"] = []
    failed, out = core_call("propose", {"action": "sync_memory",
                                        "parameters": {"host": "host-1", "projects": ["repo-1"]}})
    assert not failed, out
    sent = json.dumps(remote.requests, default=str)
    assert remote.requests, out  # the action did contact the Remote
    assert made["digest"] not in sent and class_grants.COLLECTION not in sent
    assert "class_grant" not in sent and "approved_under" not in sent
    for path in SRC.glob("remote*.py"):
        text = path.read_text(encoding="utf-8")
        assert "class_grants" not in text and class_grants.COLLECTION not in text, path.name


# --- Security review (F2.2) -------------------------------------------------------------

@pytest.mark.parametrize("model", ["openai:gpt-4o", "anthropic:claude-x", "ollama-cloud:gemma4:31b",
                                   "ollama-local:gpt-oss:120b-cloud"])
def test_code_task_on_a_route_that_might_be_paid_asks(home, core_call, coding, monkeypatch, model):
    monkeypatch.setenv("AMAZONIA_MODEL", model)
    grant(home.store, ["local-write"], session=SESSION)
    out = _code(core_call)
    assert out["status"] == "pending" and coding == []
    assert "approved_under" not in home.store.get("proposals", out["id"])


def test_free_routes_are_local_ollama_and_navigator(home):
    from amazonia.grant_conditions import _free
    from amazonia.providers import navigator_scope
    assert _free("ollama-local:fixture") and _free(navigator_scope())
    assert not _free("openai:gpt-4o") and not _free("ollama-local:x:cloud") and not _free(None)
    from amazonia.covered_routes import free_route
    from amazonia.grant_conditions import _local
    for sel in ("ollama-local:fixture", "ollama-local:x:cloud", "ollama-local:gpt-oss:120b-cloud",
                "ollama-cloud:gemma4:31b", "openai:gpt-4o"):
        assert _local(sel) == free_route(sel), sel  # the restated rule matches the original


def test_investigate_code_model_route_is_checked(home):
    from amazonia.grant_conditions import holds
    assert holds(home, home.store, "investigate_code", {"model": "ollama-local:fixture"})
    assert not holds(home, home.store, "investigate_code", {"model": "openai:gpt-4o"})


def test_test_worktree_with_a_custom_wrapper_asks(home, monkeypatch):
    from amazonia.grant_conditions import holds
    monkeypatch.delenv("AMAZONIA_TEST_SANDBOX", raising=False)
    monkeypatch.delenv("AMAZONIA_TEST_SANDBOX_SHA256", raising=False)
    assert holds(home, home.store, "test_worktree", {"key": "w"})
    monkeypatch.setenv("AMAZONIA_TEST_SANDBOX", "/opt/wrapper")
    assert not holds(home, home.store, "test_worktree", {"key": "w"})
    grant(home.store, ["local-write"], session=SESSION)
    assert class_grants.find(home.store, "test_worktree", SESSION, {"key": "w"}, home) is None


def test_browser_check_cannot_reach_the_network():
    source = (SRC / "browser_check.py").read_text(encoding="utf-8")
    assert "offline=True" in source and "MAP * ~NOTFOUND" in source and 'context.route("**/*"' in source


@pytest.mark.parametrize("action", sorted(__import__("amazonia.action_effects", fromlist=["x"]).NEVER_AUTO))
def test_never_auto_actions_never_run_under_a_grant(home, handlers, action):
    grant(home.store, ["local-write", "project-setup"], all_sessions=True)
    rec = _pending(home, action, {"x": 1})
    assert class_grants.find(home.store, action, SESSION, {}) is None
    assert class_grants.auto_approve(Actions(home), rec, SESSION) is None and handlers == []


def test_project_setup_grant_covers_only_the_requested_registrations(home, core_call, tmp_path, handlers):
    from amazonia.user_turn import GATED_ACTIONS
    assert {"register_project", "register_remote_project", "register_input"} <= set(GATED_ACTIONS)
    assert class_grants.find(home.store, "register_project", SESSION) is None
    grant(home.store, ["project-setup"], session=SESSION)
    assert class_grants.find(home.store, "register_project", SESSION)
    assert class_grants.find(home.store, "register_host", SESSION) is None
    root = tmp_path / "proj-x"
    (root / ".git").mkdir(parents=True)
    record_user_turn(home.store, SESSION, "what is in this folder?")
    failed, error = core_call("propose", {"action": "register_project",
                                          "parameters": {"project": "proj-x", "directory": str(root)}})
    assert failed and error["code"] == "OPERATION_BLOCKED" and handlers == []


def test_a_gate_refusal_at_execute_leaves_it_pending_without_approved_under(home, core_call, coding,
                                                                           monkeypatch):
    grant(home.store, ["local-write"], session=SESSION)
    calls = []
    real = class_grants.find

    def revoked_by_execute(*args, **kwargs):  # holds at propose, gone inside the transaction
        calls.append(1)
        return real(*args, **kwargs) if len(calls) == 1 else None
    monkeypatch.setattr(class_grants, "find", revoked_by_execute)
    out = _code(core_call)
    saved = home.store.get("proposals", out["id"])
    assert out["status"] == "pending" and saved["status"] == "pending"
    assert "approved_under" not in saved and coding == []


def test_at_most_three_auto_runs_per_user_turn(home, core_call, coding):
    grant(home.store, ["local-write"], session=SESSION)
    record_user_turn(home.store, SESSION, "fix it")
    statuses = []
    for n in range(5):
        failed, out = core_call("propose", {"action": "code_task",
                                            "parameters": {**CODE, "task_id": f"fix-{n}"}})
        statuses.append(out["status"])
    assert statuses == ["completed"] * 3 + ["pending"] * 2 and len(coding) == 3
    record_user_turn(home.store, SESSION, "and again")
    assert _code(core_call)["status"] == "completed"


def test_grant_under_another_effect_table_is_stale(home, core_call, coding, monkeypatch, capsys):
    grant(home.store, ["local-write"], session=SESSION)
    monkeypatch.setattr(class_grants, "table_digest", lambda: "0" * 64)
    assert _code(core_call)["status"] == "pending" and coding == []
    from amazonia import cli
    monkeypatch.setattr(sys, "argv", ["amazonia", "autonomy", "show", "--state", str(home.store.root)])
    assert cli.main() == 0
    assert json.loads(capsys.readouterr().out)["action_grants"][0]["state"].startswith("stale")


def test_revoke_reports_classes_and_skips_records_without_id(home):
    grant(home.store, ["read", "local-write"], session=SESSION)
    home.store.put(class_grants.COLLECTION, "broken", {"mode": "class_grant", "classes": ["read"]})
    assert class_grants.revoke(home.store, ["read"])["classes"] == ["local-write", "read"]
    assert class_grants.active(home.store) == []


def test_unknown_session_warns_and_all_sessions_marked_in_banner(home, monkeypatch, capsys):
    from amazonia import cli
    from amazonia.chat_banner import _auto
    monkeypatch.setattr(sys, "argv", ["amazonia", "autonomy", "grant", "--class", "read", "--session",
                                      "nobody", "--state", str(home.store.root)])
    assert cli.main() == 0 and "not a known chat session" in capsys.readouterr().out
    grant(home.store, ["read"], all_sessions=True)
    shown = " ".join(_auto(home.store, SESSION))
    assert "(all sessions)" in shown and "read until" in shown
