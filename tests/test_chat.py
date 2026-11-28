import pytest
from amazonia.actions import Actions
from amazonia.home import Home
from amazonia.chat import create_tools
from amazonia.storage import Blocked


def test_approval_is_outside_model_tool_boundary(tmp_path):
    home = Home(tmp_path / "home", tmp_path / "vault")
    actions = Actions(home)
    names = [fn.__name__ for fn in create_tools(home, actions, "test-session")]
    assert "propose" in names
    assert "approved_action_result" in names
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
