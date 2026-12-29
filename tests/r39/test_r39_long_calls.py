"""R39 F3.4: capability calls that outlast Egin's MCP client, dropped sockets and piped output.

Egin (pinned revision) gives one bridge call 120 s in total; keep-alive bytes do not
extend it. Here the limits are a second or less, so the same failures happen offline.
The native test runs when AMAZONIA_EGIN_TEST_STATE names an installed Egin state.
"""
import io
import json
import os
import socket
import struct
import sys
import threading
import time
import tomllib
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from amazonia import chat as chat_module
from amazonia import egin_bridge, egin_runtime
from amazonia import project_worker as worker
from amazonia.egin_bridge import Capabilities, bridge
from amazonia.process import Result
from amazonia.skill_assets import AGENT
from amazonia.storage import Blocked, Store, checksum
from r39.test_r39_continuation import repo, run  # noqa: F401 - fixtures


def call(name, arguments, ident=1):
    return json.dumps({"jsonrpc": "2.0", "id": ident, "method": "tools/call",
                       "params": {"name": name, "arguments": arguments}}).encode()


@pytest.fixture
def binary(tmp_path, monkeypatch):
    path = tmp_path / "egin"
    path.write_text("test-only binary placeholder")
    monkeypatch.setenv("AMAZONIA_EGIN_BIN", str(path))
    monkeypatch.setenv("AMAZONIA_EGIN_SHA256", checksum(path))
    return path


def egin_like(seen, client_timeout):
    """A runner that calls the bridge as Egin does: one POST with a total deadline."""
    def runner(argv, **kwargs):
        payload = json.loads(kwargs["data"])
        env = kwargs["env"]
        if not seen:
            request = urllib.request.Request(
                env["AMAZONIA_EGIN_BRIDGE_URL"], data=call("long_action", {"value": "x"}),
                headers={"Authorization": "Bearer " + env["AMAZONIA_EGIN_BRIDGE_TOKEN"]})
            try:
                with urllib.request.urlopen(request, timeout=client_timeout) as response:
                    result = json.load(response)["result"]
                content = ("error: " if result["isError"] else "") + result["content"][0]["text"]
            except (urllib.error.URLError, TimeoutError):
                content = "error: error sending request: operation timed out"
            seen.append(content)
            out = {"messages": [{"role": "tool", "content": content, "tool_call_id": "c1"}],
                   "events": [{"type": "tool_result", "output": content}],
                   "stats": {}, "status": "running"}
        else:
            seen.append(payload["messages"][0]["content"])
            out = {"messages": payload["messages"] + [{"role": "assistant", "content": "ready"}],
                   "events": [{"type": "done", "text": "ready"}], "stats": {}, "status": "done"}
        return Result(0, json.dumps({"result": out}) + "\n", "")
    return runner


@pytest.mark.parametrize("fails", [False, True])
def test_long_call_reaches_the_model_with_its_real_result(tmp_path, binary, monkeypatch, fails):
    monkeypatch.setattr(egin_bridge, "REPLY_DEADLINE", 0.2, raising=False)
    ran = []

    def long_action(value: str) -> dict:
        """Fixture capability."""
        time.sleep(1.5)
        ran.append(value)
        if fails:
            raise Blocked("fixture failure")
        return {"id": "p-fixture", "status": "completed"}

    store, seen = Store(tmp_path / "state"), []
    session = egin_runtime.EginSession(store, "core", "ollama-local:fixture", "Use the tool.",
                                       [long_action], runner=egin_like(seen, 0.8))
    assert session.turn("Run it", timeout=60, max_steps=5)["text"] == "ready"
    assert ran == ["x"]
    placeholder, shown_to_model = seen
    assert "timed out" not in placeholder and json.loads(placeholder)["status"] == "still_running"
    state = store.get("egin_sessions", "core")
    if fails:
        assert shown_to_model.startswith("error: ") and "OPERATION_BLOCKED" in shown_to_model
    else:
        assert json.loads(shown_to_model) == {"id": "p-fixture", "status": "completed"}
    assert "still_running" not in json.dumps(state)
    receipts = list((store.root / "tool_receipts").glob("*.json"))
    assert [json.loads(p.read_text())["status"] for p in receipts] == ["failed" if fails else "returned"]


def test_client_disconnect_logs_the_traceback_and_prints_nothing(tmp_path, capfd):
    done = []

    def slow() -> str:
        """Fixture capability."""
        time.sleep(0.5)
        done.append(True)
        return "x" * 200_000

    caps = Capabilities([slow])
    caps.log_path = tmp_path / "egin_bridge.log"
    with bridge(caps) as (url, token):
        port = int(url.split(":")[2].split("/")[0])
        body = call("slow", {})
        client = socket.create_connection(("127.0.0.1", port))
        client.sendall(b"POST /mcp HTTP/1.1\r\nHost: x\r\nAuthorization: Bearer " + token.encode()
                       + b"\r\nContent-Length: " + str(len(body)).encode() + b"\r\n\r\n" + body)
        time.sleep(0.2)
        client.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
        client.close()
    out = capfd.readouterr()
    assert done == [True]
    assert "Traceback" not in out.err + out.out
    assert "Traceback" in caps.log_path.read_text(encoding="utf-8")


def test_chat_survives_a_character_the_piped_encoding_lacks(tmp_path, monkeypatch):
    raw = io.BytesIO()
    piped = io.TextIOWrapper(raw, encoding="cp1252")
    monkeypatch.setattr(sys, "stdout", piped)
    monkeypatch.setattr("amazonia.session_registry.open_interactive",
                        lambda *a: __import__("contextlib").nullcontext("core"))
    monkeypatch.setattr(chat_module, "_chat_owned", lambda *a, **k: print("a \u2192 b") or 0)
    home = type("Home", (), {"store": Store(tmp_path / "state")})()
    assert chat_module.chat(home, model="ollama-local:fixture", session="core", plain=True) == 0
    piped.flush()
    assert raw.getvalue().split() == [b"a", b"?", b"b"]


def test_truncation_matches_the_agent_definition():
    from amazonia.deferred_calls import TOOL_OUTPUT_MAX
    settings = tomllib.loads(AGENT.joinpath("agent.toml").read_text(encoding="utf-8"))
    assert TOOL_OUTPUT_MAX == settings["tool_output_max"]


@pytest.mark.parametrize("fails", [False, True])
def test_native_egin_reads_the_real_result_of_a_deferred_call(tmp_path, mock_provider, monkeypatch, fails):
    source = os.environ.get("AMAZONIA_EGIN_TEST_STATE")
    if not source:
        pytest.skip("Set AMAZONIA_EGIN_TEST_STATE to the installed Egin state directory")
    path, sha = egin_runtime.verified_binary(Store(Path(source)))
    monkeypatch.setenv("AMAZONIA_EGIN_BIN", str(path))
    monkeypatch.setenv("AMAZONIA_EGIN_SHA256", sha)
    settings, env = egin_runtime.model_settings("ollama-local:fixture")
    settings["base_url"] = mock_provider.url + "/v1"
    monkeypatch.setattr(egin_runtime, "model_settings", lambda selection: (settings, env))
    monkeypatch.setattr(egin_bridge, "REPLY_DEADLINE", 1.0)

    def long_action(value: str) -> dict:
        """Fixture capability."""
        time.sleep(3)
        if fails:
            raise Blocked("fixture failure")
        return {"id": "p-fixture", "status": "completed", "note": "a \u2192 b"}

    mock_provider.replies.extend([("amazonia__long_action", {"value": "x"}), "verified"])
    store = Store(tmp_path / "state")
    session = egin_runtime.EginSession(store, "native", "ollama-local:fixture", "Use the tool.",
                                       [long_action])
    assert session.turn("Run it", timeout=60, max_steps=5)["text"] == "verified"
    shown = [m["content"] for m in mock_provider.requests[-1]["messages"] if m["role"] == "tool"]
    assert len(shown) == 1 and "still_running" not in shown[0]
    if fails:
        assert shown[0].startswith("error: ") and "OPERATION_BLOCKED" in shown[0]
    else:
        assert json.loads(shown[0])["note"] == "a \u2192 b"
    assert "still_running" not in json.dumps(store.get("egin_sessions", "native"))


def fire(env):
    request = urllib.request.Request(
        env["AMAZONIA_EGIN_BRIDGE_URL"], data=call("long_action", {"value": "x"}),
        headers={"Authorization": "Bearer " + env["AMAZONIA_EGIN_BRIDGE_TOKEN"]})
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return json.load(response)["result"]["content"][0]["text"]
    except OSError:
        return ""


def done_step(payload, content):
    out = {"messages": payload.get("messages", []) + [{"role": "assistant", "content": content}],
           "events": [{"type": "done", "text": content}], "stats": {}, "status": "done"}
    return Result(0, json.dumps({"result": out}) + "\n", "")


@pytest.mark.parametrize("answered", [True, False], ids=["answered", "in_flight"])
def test_a_stopped_steps_wait_is_never_credited_to_the_retry(tmp_path, binary, monkeypatch, answered):
    """The placeholder of a stopped step must not stay pending (Home chat extends by the wait)."""
    monkeypatch.setattr(egin_bridge, "REPLY_DEADLINE", 0.2 if answered else 0.6)

    def long_action(value: str) -> dict:
        """Fixture capability."""
        time.sleep(1.2)
        return {"status": "completed"}

    long_action.replay_safe_read = True
    store, expires = Store(tmp_path / "state"), []

    def runner(argv, **kwargs):
        expires.append(store.get("egin_sessions", "core")["expires"])
        if len(expires) == 1:
            client = threading.Thread(target=fire, args=(kwargs["env"],))
            client.start()
            client.join() if answered else time.sleep(0.2)
            return Result(1, "", "")
        time.sleep(1.0)
        return done_step(json.loads(kwargs["data"]), "ready")

    session = egin_runtime.EginSession(store, "core", "ollama-local:fixture", "", [long_action], runner=runner)
    assert session.turn("Run it", timeout=60, max_steps=5)["text"] == "ready"
    assert store.get("egin_sessions", "core")["expires"] == expires[0]


@pytest.mark.parametrize("room", [100, 0.5, 0])
def test_a_worker_step_clock_is_extended_only_up_to_its_bound(tmp_path, binary, monkeypatch, room):
    monkeypatch.setattr(egin_bridge, "REPLY_DEADLINE", 0.2)

    def long_action(value: str) -> dict:
        """Fixture capability."""
        time.sleep(1.5)
        return {"status": "completed"}

    store, seen, expires = Store(tmp_path / "state"), [], []
    inner = egin_like(seen, 5)

    def runner(argv, **kwargs):
        if not expires:
            expires.append(store.get("egin_sessions", "core")["expires"])
            session.extend_until = expires[0] + room
        return inner(argv, **kwargs)

    session = egin_runtime.EginSession(store, "core", "ollama-local:fixture", "Use the tool.",
                                       [long_action], runner=runner)
    session.turn("Run it", timeout=60, max_steps=5)
    extended = store.get("egin_sessions", "core")["expires"] - expires[0]
    if room == 100:
        assert 1.0 < extended < 3
    else:
        assert extended == pytest.approx(room, abs=1e-3)


def test_worker_turns_bound_their_extension_by_the_approved_walltime(home, repo, monkeypatch):
    bounds = []

    class Session:
        def __init__(self, store, session, selection, instructions, functions):
            pass

        def turn(self, prompt, *, timeout, max_steps=30):
            bounds.append(getattr(self, "extend_until", None))
            return {"text": "done", "turn_events": [], "stats": {}}

    monkeypatch.setattr(worker, "EginSession", Session)
    monkeypatch.setattr(worker, "approved_default", lambda root, model: "ollama-local:fixture")
    monkeypatch.setattr(worker, "verified_binary", lambda store: None)
    before = time.time()
    run(home, "Alpha first step", timeout=300)
    assert bounds[0] is not None and before + 200 < bounds[0] <= time.time() + 300
