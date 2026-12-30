"""R38 P1.3 native: the step log through the installed Egin binary and the loopback mock provider.

Skipped unless AMAZONIA_EGIN_TEST_STATE names an installed Egin state directory.
No model or network calls are made.
"""
import sys
from pathlib import Path

import pytest

from amazonia import cli
from amazonia import egin_runtime as runtime
from amazonia.provider_errors import ProviderRefused
from amazonia.storage import Store
from .native_state import verified_native_binary

SECRET = "sk-native-trace-secret"
HOME_FILE = str(Path.home() / "private-native-root" / "reads.csv")
USAGE = {"prompt_tokens": 120, "completion_tokens": 9, "prompt_tokens_details": {"cached_tokens": 64},
         "completion_tokens_details": {"reasoning_tokens": 4}}


@pytest.fixture
def provider(mock_provider, monkeypatch):
    verified_native_binary(monkeypatch)
    settings, env = runtime.model_settings("ollama-local:fixture")
    settings["base_url"] = mock_provider.url + "/v1"
    monkeypatch.setattr(runtime, "model_settings", lambda selection: (settings, env))
    return mock_provider


def agent(tmp_path, pings):
    def ping(value: str) -> str:
        """Record one fixture value."""
        pings.append(value)
        if SECRET in value:
            raise ValueError("Rejected " + value)
        return "pong"

    store = Store(tmp_path / "state")
    return store, runtime.EginSession(store, "native", "ollama-local:fixture", "Use the tool.", [ping])


def test_native_steps_log_actual_usage_codes_and_a_fatal_status(tmp_path, provider, monkeypatch, capsys):
    provider.usage = USAGE
    provider.replies.extend([("amazonia__ping", {"value": SECRET + HOME_FILE}), 400, "verified"])
    pings = []
    store, session = agent(tmp_path, pings)
    with pytest.raises(ProviderRefused, match="resume-turn") as error:
        session.turn("Check " + SECRET, timeout=60, max_steps=5)
    assert error.value.http_status == 400 and len(provider.requests) == 2
    checkpoint = store.get("egin_sessions", "native")
    assert checkpoint["status"] == "running" and not checkpoint["inflight"]
    assert checkpoint["last_recovery"]["reason"] == "native_error"
    assert session.turn(None, timeout=60, max_steps=5)["text"] == "verified"
    assert pings == [SECRET + HOME_FILE] and len(provider.requests) == 3
    steps = store.get("egin_step_log", "native")["steps"]
    assert [(s["status"], s["reason"]) for s in steps] == [("running", None), ("stopped", "native_error"),
                                                          ("done", None)]
    expected = {"prompt_tokens": 120, "cached_tokens": 64, "completion_tokens": 9, "reasoning_tokens": 4,
                "model_calls": 1}
    for step in (steps[0], steps[2]):
        assert {k: step["usage"][k] for k in expected} == expected
        assert isinstance(step["usage"]["egin_wall_ms"], int) and isinstance(step["model_ms"], int)
    assert steps[0]["tools"] == ["amazonia__ping"] and steps[0]["error_codes"] == ["INVALID_ARGUMENTS"]
    assert steps[1]["http_status"] == 400 and steps[1]["usage"]["model_calls"] == 0
    provider.replies.append("again")
    assert session.turn("Again", timeout=60, max_steps=2)["text"] == "again"
    steps = store.get("egin_step_log", "native")["steps"]
    # Egin writes its system message (with the first turn's workspace path) once per session,
    # so the prefix stays the same across steps and turns.
    changed = [s["system_message_changed"] for s in steps[1:]]
    assert steps[0]["system_message_digest"] and changed == [False, False, False]
    text = (store.root / "egin_step_log" / "native.json").read_text(encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["amazonia", "trace", "native", "--state", str(store.root)])
    assert cli.main() == 0
    text += capsys.readouterr().out
    assert SECRET not in text and "private-native-root" not in text and str(Path.home()) not in text
    assert "amazonia-egin-" not in text


def test_native_rate_limit_retries_are_invisible_to_the_step_log(tmp_path, provider):
    provider.replies.extend([429, "verified"])
    store, session = agent(tmp_path, [])
    assert session.turn("Check", timeout=60, max_steps=3)["text"] == "verified"
    steps = store.get("egin_step_log", "native")["steps"]
    # Egin retries 429 and 5xx inside one model call and reports no count: one clean step.
    assert len(steps) == 1 and steps[0]["status"] == "done" and steps[0]["http_status"] is None
    assert len(provider.requests) == 2
