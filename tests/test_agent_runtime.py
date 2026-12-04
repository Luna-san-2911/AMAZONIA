"""Core and the optional independent reviewer use a scoped Egin capability set."""
from amazonia.actions import Actions
from amazonia.core_tools import create_tools
from amazonia.egin_bridge import Capabilities
from amazonia.home import Home


def test_core_uses_scoped_capabilities_and_human_approval(tmp_path):
    home = Home(tmp_path / "state", tmp_path / "vault")
    actions = Actions(home)
    tools = create_tools(home, actions, "core")
    caps = Capabilities(tools)
    names = {f.__name__ for f in tools}
    assert "review_science" in names
    assert names.isdisjoint({"bash", "execute", "approve", "write_code", "reject"})
    assert len(caps.specs) == len(names) == 8
    proposal = next(f for f in tools if f.__name__ == "propose")
    result = proposal("remember", {"project": "blueberry", "text": "Scope matters"})
    assert result["status"] == "pending"
    assert actions.pending("core")
    assert home.store.get("project_memory", "blueberry") is None
