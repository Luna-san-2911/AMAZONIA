"""Real Deep Agents wiring smoke, without model-provider network calls."""
from unittest.mock import patch
import pytest
pytest.importorskip("deepagents")
from amazonia.home import Home
from amazonia.chat import create_supervisor


def test_supervisor_supplies_state_backend_and_scoped_tools(tmp_path):
    home = Home(tmp_path / "home", tmp_path / "vault")
    class Compiled:
        pass
    with patch("deepagents.create_deep_agent", return_value=Compiled()) as create:
        graph = create_supervisor("fake:test", home, "session1", object())
    assert isinstance(graph, Compiled)
    kwargs = create.call_args.kwargs
    assert kwargs["name"] == "amazonia-core"
    assert kwargs["checkpointer"] is not None
    assert any(fn.__name__ == "propose" for fn in kwargs["tools"])
    assert all(fn.__name__ != "execute" for fn in kwargs["tools"])
    assert kwargs["subagents"][0]["name"] == "scout"
    assert "scientific acceptance" in kwargs["system_prompt"].lower()
