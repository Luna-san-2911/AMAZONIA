"""R38 Stage A native guards through the installed Egin binary and the loopback mock provider.

Skipped unless AMAZONIA_EGIN_TEST_STATE names an installed Egin state directory.
No model or network calls are made.
"""
import json
import os
from pathlib import Path

import pytest

from amazonia import egin_runtime as runtime
from amazonia.egin_bridge import replay_safe_read
from amazonia.storage import Blocked, Store


@pytest.fixture
def provider(mock_provider, monkeypatch):
    source = os.environ.get("AMAZONIA_EGIN_TEST_STATE")
    if not source:
        pytest.skip("Set AMAZONIA_EGIN_TEST_STATE to the installed Egin state directory")
    binary, sha = runtime.verified_binary(Store(Path(source)))
    monkeypatch.setenv("AMAZONIA_EGIN_BIN", str(binary))
    monkeypatch.setenv("AMAZONIA_EGIN_SHA256", sha)
    settings, env = runtime.model_settings("ollama-local:fixture")
    settings["base_url"] = mock_provider.url + "/v1"
    monkeypatch.setattr(runtime, "model_settings", lambda selection: (settings, env))
    return mock_provider


def agent(tmp_path, pings, *, local=False, extra=()):
    def ping(value: str) -> str:
        """Record one fixture value."""
        pings.append(value)
        return "pong"

    store = Store(tmp_path / "state")
    return store, runtime.EginSession(store, "native", "ollama-local:fixture", "Use the tool.",
                                      [ping, *extra], local_session=local)


def test_rate_limit_is_retried_without_duplicate_dispatch(tmp_path, provider):
    provider.replies.extend([429, ("amazonia__ping", {"value": "fixture"}), "verified"])
    pings = []
    assert agent(tmp_path, pings)[1].turn("Check", timeout=60, max_steps=4)["text"] == "verified"
    assert pings == ["fixture"] and len(provider.requests) == 3


@pytest.mark.parametrize("failures", [[503] * 12, [10.0]], ids=["server-errors", "stall-past-timeout"])
def test_provider_failure_after_a_dispatch_keeps_a_safe_checkpoint(tmp_path, provider, failures):
    provider.replies.extend([("amazonia__ping", {"value": "fixture"}), *failures])
    pings = []
    store, session = agent(tmp_path, pings)
    with pytest.raises(Blocked, match="safe checkpoint preserved"):
        session.turn("Check", timeout=8, max_steps=4)
    state = store.get("egin_sessions", "native")
    assert pings == ["fixture"]
    assert state["status"] == "running" and not state["inflight"]


def test_truncated_arguments_never_dispatch(tmp_path, provider):
    provider.replies.extend([("amazonia__ping", '{"value": "fix'), "recovered"])
    pings = []
    assert agent(tmp_path, pings)[1].turn("Check", timeout=20, max_steps=3)["text"] == "recovered"
    results = [m["content"] for m in provider.requests[-1]["messages"] if m.get("role") == "tool"]
    assert pings == [] and len(results) == 1 and "not valid JSON" in results[0]


def test_function_markup_in_content_is_not_executed(tmp_path, provider):
    markup = "<function=amazonia__ping>\n<parameter=value>\nfixture\n</parameter>\n</function>"
    provider.replies.extend([markup, "done"])
    pings = []
    store, session = agent(tmp_path, pings)
    try:
        session.turn("Check", timeout=20, max_steps=3)
    except Blocked:
        assert not store.get("egin_sessions", "native")["inflight"]
    # Observed on the pinned Egin: the markup ends the turn as plain answer text. Never executed.
    assert pings == []
    assert not [e for e in store.get("egin_sessions", "native")["events"] if e.get("type") == "tool_call"]


def test_mixed_parallel_calls_record_effect_intent_before_the_unsafe_dispatch(tmp_path, provider):
    observed, store_box = [], []

    @replay_safe_read
    def look() -> str:
        """Replay-safe read."""
        return "seen"

    def act(value: str) -> str:
        """Not replay-safe."""
        store = store_box[0]
        state = store.get("egin_sessions", "native")
        observed.append((store.get("egin_effect_intents", "native"), state.get("local_inflight_step")))
        return "acted"

    provider.replies.extend([[("amazonia__look", {}), ("amazonia__act", {"value": "fixture"})], "verified"])
    store, session = agent(tmp_path, [], local=True, extra=(look, act))
    store_box.append(store)
    assert session.turn("Check", timeout=30, max_steps=4)["text"] == "verified"
    assert len(observed) == 1
    intent, step = observed[0]
    assert intent == {"step": step} and isinstance(step, str)
    results = [m for m in provider.requests[-1]["messages"] if m.get("role") == "tool"]
    assert sorted(json.loads(m["content"]) if m["content"].startswith('"') else m["content"]
                  for m in results) == ["acted", "seen"]


def test_a_native_step_accepts_a_transcript_without_old_reasoning(tmp_path, provider):
    provider.replies.extend([("amazonia__ping", {"value": "one"}), "first answer"])
    pings = []
    store, session = agent(tmp_path, pings)
    assert session.turn("Request one", timeout=30, max_steps=3)["text"] == "first answer"
    # The loopback provider sends no reasoning: give the stored replies what a reasoning model leaves.
    state = store.get("egin_sessions", "native")
    rows = state["messages"]
    assert [row["role"] for row in rows] == ["system", "user", "assistant", "tool", "assistant"]
    for row in rows[2:]:
        if row["role"] == "assistant":
            row["reasoning_content"] = "fixture reasoning"
    rows[4:4] = [{"role": "assistant", "content": "", "reasoning_content": "fixture reasoning only"},
                 {"role": "user", "content": "Your last reply was empty.", "egin_empty_nudge": True}]
    store.put("egin_sessions", "native", state)
    sent = len(provider.requests)
    provider.replies.extend([("amazonia__ping", {"value": "two"}), "second answer"])
    assert session.turn("Request two", timeout=30, max_steps=3)["text"] == "second answer"
    assert pings == ["one", "two"] and len(provider.requests) == sent + 2
    for request in provider.requests[sent:]:
        messages = request["messages"]
        assert [m for m in messages if "reasoning_content" in m] == []
        assert [m for m in messages if m["role"] == "assistant" and not m.get("content")
                and not m.get("tool_calls")] == []
        assert "Request one" in json.dumps(messages) and "Your last reply was empty." not in json.dumps(messages)
    stored = store.get("egin_sessions", "native")["messages"]
    assert [m for m in stored if "reasoning_content" in m] == []
