import json

import pytest
from amazonia.actions import Actions
from amazonia.chat import chat
from amazonia.chat_terminal import ChatTerminal
from amazonia.home import Home
from amazonia.core_tools import create_tools
from amazonia.egin_bridge import MAX_TOOLS
from amazonia.storage import Blocked


def test_plain_chat_formats_markdown_and_preserves_code_and_json(capsys):
    terminal = ChatTerminal(plain=True)
    terminal.reply('**Ready**\n\n```powershell\npython "my script.py" \'one two\'\n```\n\n'
                   '\x1b[2J\x1b]0;injected title\x07')
    shown = capsys.readouterr().out
    assert "Ready" in shown
    assert "**" not in shown and "```" not in shown
    assert 'python "my script.py" \'one two\'' in shown
    assert "\x1b" not in shown and "injected title" not in shown
    parameters = {"text": "Coffee\x85notes"}
    terminal.json(json.dumps(parameters, ensure_ascii=False))
    assert json.loads(capsys.readouterr().out) == parameters


def test_chat_shows_activity_and_requires_trusted_confirmation(tmp_path, monkeypatch, capsys):
    from amazonia import egin_runtime

    home = Home(tmp_path / "home", tmp_path / "vault")
    actions = Actions(home)
    rec = actions.propose("remember", {"project": "coffee", "text": "fixture text"}, "chat-test")
    proposal = rec["id"]
    monkeypatch.setattr(egin_runtime, "verified_binary", lambda store: None)

    def turn(self, message, *, progress):
        progress("model_waiting", "")
        progress("tool_started", "action_history")
        progress("tool_finished", "action_history")
        return {"text": "**Updated**", "turn_events": []}

    monkeypatch.setattr(egin_runtime.EginSession, "turn", turn)
    replies = iter(["status", f"details {proposal}", f"approve {proposal}", "n", "yes", "y", "exit"])
    prompts = []

    def answer(prompt):
        if "[y/N]" in prompt:
            assert actions.get(proposal, "chat-test")["status"] == "pending"
        prompts.append(prompt)
        return next(replies)

    monkeypatch.setattr("builtins.input", answer)
    assert chat(home, model="ollama-local:fixture", session="chat-test", plain=True) == 0
    stdout, stderr = capsys.readouterr()
    assert "Updated" in stdout and "**Updated**" not in stdout
    assert stdout.index("Pending approval") < stdout.index("Review requested action")
    assert stdout.count(rec["fingerprint"]) == 2
    assert '"text": "fixture text"' in stdout
    assert "Not executed." in stdout and "Action receipt" in stdout
    assert sum("[y/N]" in prompt for prompt in prompts) == 2
    assert not actions.pending("chat-test")
    assert "Waiting for the model" in stderr and "Reading action receipts" in stderr
    assert "Running approved action remember" in stderr
    assert "fixture text" not in stderr and "\x1b" not in stderr


def test_chat_work_reports_saved_receipts_without_a_model_turn(tmp_path, monkeypatch, capsys):
    from amazonia import egin_runtime

    home = Home(tmp_path / "home", tmp_path / "vault")
    actions = Actions(home)
    own = actions.propose("remember", {"project": "coffee", "text": "local"}, "task-view")
    other = actions.propose("remember", {"project": "coffee", "text": "other"}, "other-session")
    home.store.put("egin_sessions", "task-view", {"status": "running", "inflight": True})
    home.store.put("session_focus", "task-view", {"project": "coffee"})
    monkeypatch.setattr(egin_runtime, "verified_binary", lambda store: None)
    monkeypatch.setattr(egin_runtime.EginSession, "turn", lambda *a, **k: pytest.fail("unexpected model call"))
    commands = iter(["/work", f"/work {own['id']}", f"/work {other['id']}", "exit"])
    monkeypatch.setattr("builtins.input", lambda _: next(commands))

    assert chat(Home(home.store.root, tmp_path / "vault"), model="ollama-local:fixture",
                session="task-view", plain=True) == 0
    shown = capsys.readouterr().out
    assert '"active_project": "coffee"' in shown
    assert '"model_turn": "needs_reconciliation"' in shown
    assert shown.count(own["id"]) == 2
    assert other["id"] not in shown
    assert "Unknown proposal in this conversation" in shown


def test_chat_follows_up_on_uncertain_action_without_replaying(tmp_path, monkeypatch, capsys):
    from amazonia import egin_runtime

    home = Home(tmp_path / "home", tmp_path / "vault")
    actions = Actions(home)
    proposal = actions.propose("remember", {"project": "coffee", "text": "fixture"}, "recovery")
    dispatched = []

    def fail(self, action, parameters):
        dispatched.append(action)
        raise Blocked("fixture outcome unconfirmed")

    def follow_up(self, prompt, *, progress):
        assert "needs reconciliation" in prompt and "Never replay" in prompt
        receipt = actions.receipt(proposal["id"], "recovery")
        assert receipt["status"] == "needs_reconciliation"
        return {"text": "The saved receipt confirms an uncertain outcome.", "turn_events": []}

    monkeypatch.setattr(Actions, "_dispatch", fail)
    monkeypatch.setattr(egin_runtime, "verified_binary", lambda store: None)
    monkeypatch.setattr(egin_runtime.EginSession, "turn", follow_up)
    commands = iter(["yes", "y", "exit"])
    monkeypatch.setattr("builtins.input", lambda _: next(commands))
    assert chat(home, model="ollama-local:fixture", session="recovery", plain=True) == 0
    shown = capsys.readouterr().out
    assert "Action needs reconciliation" in shown and "uncertain outcome" in shown
    assert dispatched == ["remember"]


def test_approval_is_outside_model_tool_boundary(tmp_path):
    home = Home(tmp_path / "home", tmp_path / "vault")
    actions = Actions(home)
    names = [fn.__name__ for fn in create_tools(home, actions, "test-session")]
    assert "propose" in names
    assert "action_history" in names
    assert "inspect_status" in names
    assert "read_context" in names
    assert "software_context" in names
    assert "skill_library" in names
    assert "action_schema" in names
    assert len(names) == 8
    assert len(names) <= MAX_TOOLS
    assert "execute" not in names
    assert "reject" not in names
    p = actions.propose("remember", {"project": "coffee", "text": "Remember preference"},
                        "test-session")
    assert p["status"] == "pending"
    with pytest.raises(Blocked):
        actions.execute(p["id"], "test-session", "wrong")
    out = actions.execute(p["id"], "test-session", p["fingerprint"])
    assert out["id"] == "user-" + out["id"].split("user-")[1] if "id" in out else True
    assert not actions.pending("test-session")
    with pytest.raises(Blocked):
        actions.execute(p["id"], "test-session", p["fingerprint"])


def test_pending_proposals_are_session_scoped(tmp_path):
    home = Home(tmp_path / "home", tmp_path / "vault")
    actions = Actions(home)
    p = actions.propose("remember", {"project": "p", "text": "x"}, "one")
    assert not actions.pending("two")
    with pytest.raises(Blocked):
        actions.get(p["id"], "two")
    assert actions.reject(p["id"], "one")["rejected"] == p["id"]
    assert not actions.pending("one")

def test_focused_tools_preserve_all_approved_action_schemas(tmp_path):
    from amazonia.actions import ACTIONS
    home = Home(tmp_path / "home", tmp_path / "vault")
    actions = Actions(home)
    by_name = {fn.__name__: fn for fn in create_tools(home, actions, "session")}
    declared = by_name["action_schema"]()
    assert set(declared["available_actions"]) == ACTIONS
    for action in ACTIONS:
        selected = by_name["action_schema"](action)
        assert selected["action"] == action
        assert isinstance(selected["parameters"], dict)
    with pytest.raises(ValueError):
        by_name["action_schema"]("unreviewed_action")


def test_read_only_scopes_are_separate_from_approval(tmp_path):
    home = Home(tmp_path / "home", tmp_path / "vault")
    tools = {fn.__name__: fn for fn in create_tools(home, Actions(home), "research")}
    assert tools["read_context"]("projects") == []
    assert tools["inspect_status"]("activity") is not None
    assert isinstance(tools["skill_library"]("list"), list)
    with pytest.raises(ValueError):
        tools["read_context"]("brief")
    with pytest.raises(ValueError):
        tools["inspect_status"]("campaign")
    with pytest.raises(ValueError):
        tools["software_context"]("recipe")
    with pytest.raises(ValueError):
        tools["inspect_status"]("activity", limit=99999)
