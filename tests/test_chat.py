import pytest
from amazonia.actions import Actions
from amazonia.home import Home
from amazonia.chat import create_tools, CORE_SCRATCH_TOOLS, MAX_MODEL_TOOLS
from amazonia.storage import Blocked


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
    assert len(names) == 7
    assert len(names) + len(CORE_SCRATCH_TOOLS) + 8 <= MAX_MODEL_TOOLS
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
