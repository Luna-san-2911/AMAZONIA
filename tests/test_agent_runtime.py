"""Real Deep Agents wiring smoke, without model-provider network calls."""
from unittest.mock import patch
import pytest
pytest.importorskip("deepagents")
from amazonia.home import Home
from amazonia.chat import create_supervisor, MAX_MODEL_TOOLS, CORE_SCRATCH_TOOLS, SCOUT_SCRATCH_TOOLS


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
    assert len(kwargs["tools"]) == 7
    assert len(CORE_SCRATCH_TOOLS) == 4
    assert any(fn.__name__ == "propose" for fn in kwargs["tools"])
    assert {tool.name for tool in kwargs["middleware"][0].tools} == set(CORE_SCRATCH_TOOLS)
    assert all(fn.__name__ != "execute" for fn in kwargs["tools"])
    assert kwargs["subagents"][0]["name"] == "scout"
    # One read-only evidence reader. Scout cannot access a shell or internet.
    assert [tool.__name__ for tool in kwargs["subagents"][0]["tools"]] == ["review_evidence"]
    assert len(kwargs["subagents"][0]["tools"]) + len(SCOUT_SCRATCH_TOOLS) + 8 <= MAX_MODEL_TOOLS
    assert "terminal-approved search" in kwargs["subagents"][0]["system_prompt"]
    assert {tool.name for tool in kwargs["subagents"][0]["middleware"][0].tools} == set(SCOUT_SCRATCH_TOOLS)
    assert len(SCOUT_SCRATCH_TOOLS) + 8 <= MAX_MODEL_TOOLS
    assert "scientific acceptance" in kwargs["system_prompt"].lower()
    from deepagents.profiles.harness.harness_profiles import _harness_profile_for_model
    from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
    from langchain_core.messages import AIMessage
    dummy = FakeMessagesListChatModel(responses=[AIMessage(content="ok")])
    with patch("deepagents.create_deep_agent", return_value=Compiled()):
        create_supervisor(dummy, home, "profile-session", object())
    profile = _harness_profile_for_model(dummy, None)
    assert profile.general_purpose_subagent.enabled is False
    assert "execute" in profile.excluded_tools


def test_supervisor_invoke_with_local_fake_model(tmp_path):
    """Exercise a full Graph turn without an API key or network request."""
    from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
    from langchain_core.messages import AIMessage
    from langgraph.checkpoint.memory import InMemorySaver

    seen_tool_batches = []
    class ToolCapableFake(FakeMessagesListChatModel):
        def bind_tools(self, tools, **kwargs):
            names = [getattr(tool, "name", None) for tool in tools]
            seen_tool_batches.append(names)
            assert len(names) <= MAX_MODEL_TOOLS, ("Visible agent tool budget exceeded", names)
            assert "execute" not in names, "Core must not have host shell execution"
            return self

    home = Home(tmp_path / "home", tmp_path / "vault")
    model = ToolCapableFake(responses=[AIMessage(content="AMAZONIA is ready for planning.")])
    graph = create_supervisor(model, home, "fake-session", InMemorySaver())
    response = graph.invoke({"messages": [{"role": "user", "content": "hello"}]},
                            {"configurable": {"thread_id": "fake-session"},
                             "recursion_limit": 20})
    assert "AMAZONIA" in str(response["messages"][-1].content)

    assert seen_tool_batches
    assert all(len(set(names)) == len(names) for names in seen_tool_batches)
    assert all("execute" not in names for names in seen_tool_batches)


def test_offline_supervisor_calls_scoped_tool_and_respects_execution_boundary(tmp_path):
    """A fake tool-calling LLM exercises the real graph without external APIs."""
    from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
    from langchain_core.messages import AIMessage
    from langgraph.checkpoint.memory import InMemorySaver
    from amazonia.actions import Actions

    names_seen = []
    class ToolCallingFake(FakeMessagesListChatModel):
        def bind_tools(self, tools, **kwargs):
            names = [tool.name for tool in tools]
            names_seen.append(names)
            assert len(names) <= MAX_MODEL_TOOLS
            assert "execute" not in names
            return self

    home = Home(tmp_path / "home", tmp_path / "vault")
    messages = [
        AIMessage(content="", tool_calls=[{
            "name": "inspect_status", "args": {"scope": "overview"}, "id": "status-1",
            "type": "tool_call",
        }]),
        AIMessage(content="Registered environments inspected."),
    ]
    model = ToolCallingFake(responses=messages)
    graph = create_supervisor(model, home, "status-session", InMemorySaver())
    reply = graph.invoke({"messages": [{"role": "user", "content": "Current status?"}]},
                         {"configurable": {"thread_id": "status-session", "recursion_limit": 30}})
    assert "inspected" in reply["messages"][-1].content
    assert any(getattr(msg, "tool_call_id", None) == "status-1" for msg in reply["messages"])
    assert names_seen and all("execute" not in names for names in names_seen)
    assert Actions(home).pending("status-session") == []


def test_offline_proposal_is_not_execution(tmp_path):
    from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
    from langchain_core.messages import AIMessage
    from langgraph.checkpoint.memory import InMemorySaver
    from amazonia.actions import Actions

    class ToolCallingFake(FakeMessagesListChatModel):
        def bind_tools(self, tools, **kwargs):
            assert len(tools) <= MAX_MODEL_TOOLS
            return self

    home = Home(tmp_path / "home", tmp_path / "vault")
    model = ToolCallingFake(responses=[
        AIMessage(content="", tool_calls=[{
            "name": "propose", "args": {
                "action": "remember",
                "parameters": {"project": "coffee", "text": "Keep analysis reproducible"},
            }, "id": "proposal-1", "type": "tool_call",
        }]),
        AIMessage(content="Request prepared for terminal approval."),
    ])
    graph = create_supervisor(model, home, "approval-session", InMemorySaver())
    reply = graph.invoke({"messages": [{"role": "user", "content": "Remember this decision"}]},
                         {"configurable": {"thread_id": "approval-session", "recursion_limit": 30}})
    assert "terminal approval" in reply["messages"][-1].content
    pending = Actions(home).pending("approval-session")
    assert len(pending) == 1 and pending[0]["status"] == "pending"
    assert home.store.get("project_memory", "coffee") is None


def test_scoped_scout_tool_can_only_read_preapproved_dossiers(tmp_path):
    from amazonia.storage import Blocked
    from amazonia.research import dossier
    home = Home(tmp_path / "home", tmp_path / "vault")
    with patch("deepagents.create_deep_agent") as make:
        create_supervisor("fake:test", home, "session1", object())
    spec = make.call_args.kwargs["subagents"][0]
    assert len(spec["tools"]) == 1
    review = spec["tools"][0]
    with pytest.raises(Blocked, match="Unknown approved dossier"):
        review(project="blueberry", dossier_id="rd-unapproved")
    # No HTTP requests can result from Scout reading an already-approved dossier.
    with patch("amazonia.scout.search_literature", side_effect=AssertionError("network called")):
        from unittest.mock import patch as mock_patch
        with mock_patch("amazonia.research.search_literature", side_effect=AssertionError("network called")):
            home.store.put("research_dossiers", "rd-existing", {
                "id": "rd-existing", "request": {
                    "project": "blueberry", "question": "Genome assembly method?",
                    "scope": "autotetraploid", "queries": ["genome assembly"]},
                "records": [{"title": "Documented method",
                             "doi": "10.1000/existing", "source": "Europe PMC"}],
                "status": "metadata_collected", "novelty": "undetermined",
            })
            result = review(project="blueberry", dossier_id="rd-existing")
    assert result["total_sources"] == 1
    assert result["sources"][0]["doi"] == "10.1000/existing"
    with pytest.raises(Blocked):
        review(project="diploid", dossier_id="rd-existing")
