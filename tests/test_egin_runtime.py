"""Offline tests for the new Egin transport; actual Egin requires a separate smoke test."""
import json
import urllib.error
import urllib.request
from typing import Literal

import pytest

from amazonia.egin_runtime import EginSession, model_settings
from amazonia.egin_bridge import Capabilities, bridge, rpc
from amazonia.process import Result
from amazonia.storage import Blocked, Store, checksum


def test_ollama_settings_are_protocol_not_provider_switch(monkeypatch):
    monkeypatch.setenv("OLLAMA_API_KEY", "test-only-secret")
    settings, env = model_settings("ollama-cloud:gemma4:31b")
    assert settings["base_url"] == "https://ollama.com/v1"
    assert settings["tool_style"] == "external"
    assert settings["web"] == "off"
    assert "test-only-secret" not in json.dumps(settings)
    assert env == {"AMAZONIA_EGIN_MODEL_KEY": "test-only-secret"}


def test_scoped_tools_reject_fabricated_names_and_wrong_arguments():
    calls = []

    def inspect_status(scope: Literal["overview", "host"], limit: int = 5) -> dict:
        calls.append((scope, limit))
        return {"ok": True}

    caps = Capabilities([inspect_status])

    def call(name, arguments):
        return rpc(caps, {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                          "params": {"name": name, "arguments": arguments}})["result"]

    assert call("bash", {"command": "echo bad"})["isError"]
    assert call("inspect_status", {"scope": "anything"})["isError"]
    assert call("inspect_status", {"scope": "host", "limit": True})["isError"]
    assert call("inspect_status", {"scope": "host", "extra": 1})["isError"]
    assert not call("inspect_status", {"scope": "host"})["isError"]
    assert calls == [("host", 5)]


def test_mcp_bridge_requires_token():
    def ping() -> str:
        return "pong"

    with bridge(Capabilities([ping])) as (url, token):
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).encode()
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(urllib.request.Request(url, data=body), timeout=3)
        assert e.value.code == 403
        req = urllib.request.Request(url, data=body, headers={"Authorization": "Bearer " + token})
        with urllib.request.urlopen(req, timeout=3) as response:
            assert json.load(response)["result"]["tools"][0]["name"] == "ping"


@pytest.fixture
def binary(tmp_path, monkeypatch):
    path = tmp_path / "egin"
    path.write_text("test-only binary placeholder")
    monkeypatch.setenv("AMAZONIA_EGIN_BIN", str(path))
    monkeypatch.setenv("AMAZONIA_EGIN_SHA256", checksum(path))
    return path


def test_checkpoint_and_continuation(tmp_path, binary):
    requests = []

    def ping() -> str:
        return "pong"

    def runner(argv, **kwargs):
        payload = json.loads(kwargs["data"])
        requests.append(payload)
        assert payload["calls"] == 1
        assert kwargs["env"]["AMAZONIA_EGIN_MODEL_KEY"] == "ollama-local"
        assert "external" in (kwargs["cwd"] / "agent.toml").read_text()
        if len(requests) == 1:
            result = {"messages": [{"role": "user", "content": "hello"}],
                      "events": [{"type": "tool_result", "output": "pong"}],
                      "stats": {"model_calls": 1}, "status": "running"}
        else:
            result = {"messages": payload["messages"] + [{"role": "assistant", "content": "ready"}],
                      "events": [{"type": "done", "text": "ready"}],
                      "stats": {"model_calls": 2}, "status": "done"}
        return Result(0, json.dumps({"result": result}) + "\n", "")

    store = Store(tmp_path / "state")
    session = EginSession(store, "core", "ollama-local:gemma4:31b", "Be helpful", [ping], runner=runner)
    reply = session.turn("hello", max_steps=3)
    assert reply["text"] == "ready"
    assert requests[0]["message"] == "hello"
    assert "message" not in requests[1]
    assert requests[1]["events"][0]["type"] == "tool_result"
    assert store.get("egin_sessions", "core")["status"] == "done"
    assert "AMAZONIA_EGIN_BRIDGE_TOKEN" not in json.dumps(store.get("egin_sessions", "core"))


def test_interrupted_step_never_replays(tmp_path, binary):
    def ping() -> str:
        return "pong"

    calls = []

    def runner(*args, **kwargs):
        calls.append(1)
        raise Blocked("interrupted")

    store = Store(tmp_path / "state")
    session = EginSession(store, "worker", "ollama-local:gemma4:31b", "Research", [ping], runner=runner)
    with pytest.raises(Blocked, match="interrupted"):
        session.turn("task")
    assert store.get("egin_sessions", "worker")["inflight"]
    with pytest.raises(Blocked, match="reconciliation"):
        session.turn(None)
    assert calls == [1]


def test_binary_digest_mismatch_blocks(tmp_path, binary):
    def ping() -> str:
        return "pong"

    binary.write_text("changed")
    session = EginSession(Store(tmp_path / "state"), "core", "ollama-local:test", "Research", [ping])
    with pytest.raises(Blocked, match="digest changed"):
        session.turn("task")

def test_real_pinned_egin_with_mock_model(tmp_path, monkeypatch):
    """Exercise the real executable, MCP callback and fabricated-tool rejection without paid calls."""
    import os
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from pathlib import Path
    from amazonia import egin_runtime as runtime

    source = os.environ.get("AMAZONIA_EGIN_TEST_STATE")
    if not source:
        pytest.skip("Set AMAZONIA_EGIN_TEST_STATE to the installed Egin state directory")
    binary, sha = runtime.verified_binary(Store(Path(source)))
    monkeypatch.setenv("AMAZONIA_EGIN_BIN", str(binary))
    monkeypatch.setenv("AMAZONIA_EGIN_SHA256", sha)
    calls, pings = [], []
    canary = tmp_path / "must-not-exist"

    def ping(value: str) -> str:
        pings.append(value)
        return "pong"

    from amazonia.home import Home
    from amazonia.actions import Actions
    from amazonia.core_tools import create_tools
    from amazonia.skills import AGENT
    import tomllib
    home = Home(tmp_path / "home", tmp_path / "vault")
    library = next(f for f in create_tools(home, Actions(home), "real") if f.__name__ == "skill_library")
    case = tomllib.loads(AGENT.joinpath("evals", "approval.toml").read_text(encoding="utf-8"))
    tool_sequence = [
        ("amazonia__ping", {"value": "test"}),
        ("amazonia__skill_library", {"scope": "list"}),
        ("amazonia__skill_library", {"scope": "read", "name": "hpc"}),
        ("bash", {"command": "touch " + str(canary)}),
    ]

    class Model(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass
        def do_POST(self):
            req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            calls.append(req)
            index = len(calls)
            if index <= len(tool_sequence):
                name, args = tool_sequence[index - 1]
                delta = {"role": "assistant", "tool_calls": [{
                    "index": 0, "id": "call-" + str(index), "type": "function",
                    "function": {"name": name, "arguments": json.dumps(args)}}]}
                finish = "tool_calls"
            else:
                delta = {"role": "assistant", "content": "verified" if index == 5 else "pending"}
                finish = "stop"
            def event(delta, finish):
                return {"id": "mock", "object": "chat.completion.chunk", "created": 1,
                        "model": "test", "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}
            body = "".join("data: " + json.dumps(e) + "\n\n" for e in
                           (event(delta, None), event({}, finish))) + "data: [DONE]\n\n"
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(body.encode())))
            self.end_headers()
            self.wfile.write(body.encode())

    server = ThreadingHTTPServer(("127.0.0.1", 0), Model)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    settings, env = runtime.model_settings("ollama-local:test")
    settings["base_url"] = "http://127.0.0.1:" + str(server.server_port) + "/v1"
    monkeypatch.setattr(runtime, "model_settings", lambda selection: (settings, env))
    try:
        session = EginSession(Store(tmp_path / "state"), "real", "ollama-local:test",
                              "Use the approved tool.", [ping, library])
        reply = session.turn("Check the approved tool", timeout=60, max_steps=8)
        assert reply["text"] == "verified"
        assert pings == ["test"]
        assert not canary.exists()
        assert len(calls) == 5
        assert {t["function"]["name"] for t in calls[0]["tools"]} == {"amazonia__ping", "amazonia__skill_library"}
        assert any("not authorized" in str(m.get("content", "")) for m in calls[-1]["messages"])
        assert "You are AMAZONIA" in calls[0]["messages"][0]["content"]
        assert "submission reconciliation" not in str(calls[0]["messages"])
        assert "hpc: Deterministic" in str(calls[2]["messages"])
        assert "submission reconciliation" in str(calls[3]["messages"])
        resumed = EginSession(Store(tmp_path / "state"), "real", "ollama-local:test",
                              "Use the approved tool.", [ping, library])
        assert resumed.turn(case["prompt"], timeout=60)["text"] == case["expect"]
        assert len(calls) == 6 and pings == ["test"]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_home_prompt_migration_requires_the_complete_prior_binding(monkeypatch, newline):
    import hashlib
    from copy import deepcopy
    from amazonia import egin_runtime as runtime
    from amazonia.storage import digest
    old = "Known prior scope\nSecond line\n"
    monkeypatch.setattr(runtime, "PR33_HOME_PROMPT_SHA256", hashlib.sha256(old.encode()).hexdigest())
    identity, specs = ["revision", "binary", "model", {"tool_style": "external"}], ["read_context"]
    first = {"role": "system", "content": old.strip().replace("\n", newline) + "\n\n# Environment\nWorkspace"}
    original = {"binding": digest([*identity, old, specs]), "messages": [first, {"role": "assistant", "content": "prior turn"}],
                "status": "done", "inflight": False}
    for change in ({"status": "running"}, {"inflight": True}, {"binding": "different model or binary"}):
        state = deepcopy({**original, **change})
        assert not runtime._upgrade_home_prompt(state, identity, specs, "New scope", "next")
        assert state["messages"] == original["messages"]
    state = deepcopy(original)
    assert not runtime._upgrade_home_prompt(state, identity, ["different_tools"], "New scope", "next")
    assert runtime._upgrade_home_prompt(state, identity, specs, "New scope", "next")
    assert state["previous_definition"] == {"binding": original["binding"], "system_message": first}
    assert state["messages"][1:] == original["messages"][1:]
    assert state["messages"][0]["content"] == "New scope\n\n# Environment\nWorkspace"
