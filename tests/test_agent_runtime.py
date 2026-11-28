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


def test_supervisor_invoke_with_local_fake_model(tmp_path):
    """Exercise a full Graph turn without an API key or network request."""
    from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
    from langchain_core.messages import AIMessage
    from langgraph.checkpoint.memory import InMemorySaver

    class ToolCapableFake(FakeMessagesListChatModel):
        def bind_tools(self, tools, **kwargs):
            return self

    home = Home(tmp_path / "home", tmp_path / "vault")
    model = ToolCapableFake(responses=[AIMessage(content="AMAZONIA is ready for planning.")])
    graph = create_supervisor(model, home, "fake-session", InMemorySaver())
    response = graph.invoke({"messages": [{"role": "user", "content": "hello"}]},
                            {"configurable": {"thread_id": "fake-session"},
                             "recursion_limit": 20})
    assert "AMAZONIA" in str(response["messages"][-1].content)
