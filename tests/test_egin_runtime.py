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
        """Fixture capability."""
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


def test_progress_cannot_change_capability_results():
    events = []

    def observe(phase, name):
        events.append((phase, name))
        raise OSError("display unavailable")

    def ping(value: str) -> str:
        """Fixture capability."""
        assert events[-1] == ("tool_started", "ping")
        if value == "error":
            raise Blocked("fixture failure")
        return value

    caps = Capabilities([ping], progress=observe)
    assert caps.invoke("ping", {"value": "fixture"}) == "fixture"
    with pytest.raises(Blocked, match="fixture failure"):
        caps.invoke("ping", {"value": "error"})
    assert events == [("tool_started", "ping"), ("tool_finished", "ping"),
                      ("tool_started", "ping"), ("tool_failed", "ping")]


def test_memory_candidate_is_quarantined_before_validation_or_observation(monkeypatch):
    from amazonia import egin_bridge
    from amazonia.events import EventBus, Observer

    marker = "SYNTHETIC_CANDIDATE_QUOTE_7c9f"
    credential = "SYNTHETIC_CREDENTIAL_4a21"
    called, observed, receipts, events = [], [], [], []

    def propose(action: str, parameters: dict) -> dict:
        """Fixture proposal capability."""
        called.append((action, parameters))
        return {"status": "pending"}

    caps = Capabilities([propose])
    caps.task = {"last_failure": {"count": 0}, "evidence": []}
    caps.receipt = lambda *args: receipts.append(args)
    monkeypatch.setattr(egin_bridge, "observe_tool", lambda *args, **kwargs: observed.append((args, kwargs)))
    bus = EventBus("fixture", sink=events.append)
    caps.progress = Observer(bus)
    result = caps.invoke("propose", {"action": "memory_candidate", "parameters": {
        "text": marker, "rationale": credential, "extra": {"quote": marker}}})

    assert result == {"status": "declined", "reason": "Automatic memory candidates are disabled."}
    assert not called and not observed and not receipts
    assert caps.dispatch_counts == (1, 0)
    assert caps.task == {"last_failure": {"count": 0}, "evidence": []}
    assert marker not in json.dumps(events) and credential not in json.dumps(events)
    assert events[-2]["arguments"] == {}
    assert events[-1]["error_code"] == "MEMORY_CANDIDATE_DISABLED"

    # A replay with a different payload is refused without validation, observation, receipt,
    # or argument-bearing trace data as well.
    replay_marker = "SYNTHETIC_REPLAY_QUOTE_f319"
    replay_result = caps.invoke("propose", {"action": "memory_candidate", "parameters": {
        "text": replay_marker, "credential": "sk-replay-only-secret"}})
    assert replay_result == result
    assert not observed and not receipts and not called
    assert replay_marker not in json.dumps(events)
    assert "sk-replay-only-secret" not in json.dumps(events)
    assert events[-2]["arguments"] == {}
    assert caps.dispatch_counts == (2, 0)

    response = rpc(caps, {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                          "params": {"name": "propose", "arguments": {
                              "action": "memory_candidate", "parameters": {"text": marker}}}})
    assert marker not in json.dumps(response)


def test_mcp_bridge_requires_token():
    def ping() -> str:
        """Fixture capability."""
        return "pong"

    with bridge(Capabilities([ping])) as (url, token):
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).encode()
        for _ in range(12):
            with pytest.raises(urllib.error.HTTPError) as e:
                urllib.request.urlopen(urllib.request.Request(url, data=body), timeout=3)
            assert e.value.code == 403
            e.value.close()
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
        """Fixture capability."""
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
        """Fixture capability."""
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


@pytest.mark.parametrize("did_read", [False, True])
def test_native_exit_without_unsafe_dispatch_retries_with_new_token(tmp_path, binary, did_read):
    from amazonia.egin_bridge import replay_safe_read

    @replay_safe_read
    def ping() -> str:
        """Fixture capability."""
        return "pong"

    attempts = []

    def runner(*args, **kwargs):
        attempts.append((kwargs["env"]["AMAZONIA_EGIN_BRIDGE_TOKEN"], json.loads(kwargs["data"])))
        if len(attempts) == 1:
            if did_read:
                env = kwargs["env"]
                request = urllib.request.Request(env["AMAZONIA_EGIN_BRIDGE_URL"],
                    headers={"Authorization": "Bearer " + env["AMAZONIA_EGIN_BRIDGE_TOKEN"]},
                    data=json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                     "params": {"name": "ping"}}).encode())
                with urllib.request.urlopen(request, timeout=3) as reply:
                    assert not json.load(reply)["result"]["isError"]
            return Result(1, "", "provider fixture unavailable")
        result = {"messages": [], "events": [{"type": "done", "text": "ready"}],
                  "stats": {}, "status": "done"}
        return Result(0, json.dumps({"result": result}), "")

    store = Store(tmp_path / "state")
    session = EginSession(store, "core", "ollama-local:fixture", "", [ping], runner=runner)
    assert session.turn("task", max_steps=2)["text"] == "ready"
    assert attempts[0][0] != attempts[1][0]
    assert attempts[0][1] == attempts[1][1]
    assert store.get("egin_sessions", "core")["last_recovery"] == {
        "reason": "native_exit", "read_only_dispatches": int(did_read),
    }


def test_native_exit_after_dispatch_preserves_uncertain_effect(tmp_path, binary):
    calls = []

    def change() -> str:
        """Fixture capability."""
        calls.append("effect")
        return "applied"

    def runner(*args, **kwargs):
        env = kwargs["env"]
        request = urllib.request.Request(env["AMAZONIA_EGIN_BRIDGE_URL"],
            headers={"Authorization": "Bearer " + env["AMAZONIA_EGIN_BRIDGE_TOKEN"]},
            data=json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                             "params": {"name": "change"}}).encode())
        with urllib.request.urlopen(request, timeout=3) as reply:
            assert not json.load(reply)["result"]["isError"]
        return Result(1, "", "lost checkpoint")

    store = Store(tmp_path / "state")
    session = EginSession(store, "worker", "ollama-local:fixture", "task", [change], runner=runner)
    with pytest.raises(Blocked, match="after a capability dispatch"):
        session.turn("task")
    assert store.get("egin_sessions", "worker")["inflight"]
    with pytest.raises(Blocked, match="reconciliation"):
        session.turn(None)
    assert calls == ["effect"]


@pytest.mark.parametrize("unsafe_dispatch", [False, True])
def test_terminated_local_owner_replays_only_a_step_without_uncertain_effect(tmp_path, binary, unsafe_dispatch):
    import subprocess
    import sys
    from textwrap import dedent

    store = Store(tmp_path / "state")
    program = dedent('''
        import json, os, sys, urllib.request
        from pathlib import Path
        from amazonia.egin_runtime import EginSession
        from amazonia.storage import Store

        store = Store(Path(sys.argv[1]))
        def change() -> str:
            """Fixture capability."""
            assert store.get("egin_effect_intents", "crash")["step"] == store.get(
                "egin_sessions", "crash")["local_inflight_step"]
            store.put("fixture", "effect", {"count": 1})
            return "applied"

        def die(*args, **kwargs):
            if sys.argv[2] == "True":
                env = kwargs["env"]
                request = urllib.request.Request(env["AMAZONIA_EGIN_BRIDGE_URL"],
                    headers={"Authorization": "Bearer " + env["AMAZONIA_EGIN_BRIDGE_TOKEN"]},
                    data=json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                     "params": {"name": "change"}}).encode())
                with urllib.request.urlopen(request, timeout=3) as reply:
                    assert not json.load(reply)["result"]["isError"]
            os._exit(23)

        EginSession(store, "crash", "ollama-local:fixture", "", [change], runner=die,
                    local_session=True).turn("original task", max_steps=2)
    ''')
    stopped = subprocess.run([sys.executable, "-c", program, str(store.root), str(unsafe_dispatch)],
                             capture_output=True, timeout=15)
    assert stopped.returncode == 23, stopped.stderr
    assert store.get("egin_sessions", "crash")["inflight"]

    def change() -> str:
        """Fixture capability."""
        pytest.fail("recovery reissued the capability")

    def resume(*args, **kwargs):
        assert not unsafe_dispatch
        assert json.loads(kwargs["data"])["message"] == "original task"
        result = {"messages": [], "events": [{"type": "done", "text": "resumed"}],
                  "stats": {}, "status": "done"}
        return Result(0, json.dumps({"result": result}), "")

    session = EginSession(store, "crash", "ollama-local:fixture", "", [change], runner=resume,
                          local_session=True)
    if unsafe_dispatch:
        with pytest.raises(Blocked, match="reconciliation"):
            session.turn(None)
        assert store.get("fixture", "effect") == {"count": 1}
    else:
        assert session.turn(None)["text"] == "resumed"
        assert store.get("egin_sessions", "crash")["last_recovery"]["reason"] == "local_owner_terminated"


def test_reaped_timeout_can_resume_from_disk(tmp_path, binary):
    from amazonia.process import ProcessTimeout

    def ping() -> str:
        """Fixture capability."""
        return "pong"

    def timeout(*args, **kwargs):
        raise ProcessTimeout("fixture child reaped")

    store = Store(tmp_path / "state")
    session = EginSession(store, "core", "ollama-local:fixture", "", [ping], runner=timeout)
    with pytest.raises(Blocked, match="safe checkpoint preserved"):
        session.turn("original request", max_steps=1)
    assert store.get("egin_sessions", "core")["last_recovery"]["reason"] == "process_timeout"

    def recovered(*args, **kwargs):
        assert json.loads(kwargs["data"])["message"] == "original request"
        result = {"messages": [], "events": [{"type": "done", "text": "recovered"}],
                  "stats": {}, "status": "done"}
        return Result(0, json.dumps({"result": result}), "")

    restarted = EginSession(Store(store.root), "core", "ollama-local:fixture", "", [ping], runner=recovered)
    assert restarted.turn(None, renew_exhausted=True)["text"] == "recovered"


@pytest.mark.parametrize("expired", [False, True])
def test_home_can_resume_an_exhausted_checkpoint_without_replaying(tmp_path, binary, expired):
    store = Store(tmp_path / "state")
    requests = []

    def ping() -> str:
        """Fixture capability."""
        return "pong"

    def runner(*args, **kwargs):
        payload = json.loads(kwargs["data"])
        requests.append(payload)
        status = "running" if len(requests) == 1 else "done"
        result = {"status": status, "messages": [{"role": "user", "content": "original"}],
                  "stats": {}, "events": [{"type": "done", "text": "ready"}] if status == "done" else []}
        return Result(0, json.dumps({"result": result}), "")

    session = EginSession(store, "home", "ollama-local:fixture", "", [ping], runner=runner)
    with pytest.raises(Blocked, match="/resume"):
        session.turn("original", max_steps=1)
    if expired:
        record = store.get("egin_sessions", "home")
        store.put("egin_sessions", "home", {**record, "remaining": 1, "expires": 0})
    assert session.turn(None, renew_exhausted=True)["text"] == "ready"
    assert len(requests) == 2 and requests[0]["message"] == "original"
    assert "message" not in requests[1]


def test_binary_digest_mismatch_blocks(tmp_path, binary):
    def ping() -> str:
        """Fixture capability."""
        return "pong"

    binary.write_text("changed")
    session = EginSession(Store(tmp_path / "state"), "core", "ollama-local:test", "Research", [ping])
    with pytest.raises(Blocked, match="digest changed"):
        session.turn("task")

def test_real_pinned_egin_with_mock_model(tmp_path, monkeypatch, mock_provider):
    """Exercise the real executable, MCP callback and fabricated-tool rejection without paid calls."""
    import os
    from pathlib import Path
    from amazonia import egin_runtime as runtime

    source = os.environ.get("AMAZONIA_EGIN_TEST_STATE")
    if not source:
        pytest.skip("Set AMAZONIA_EGIN_TEST_STATE to the installed Egin state directory")
    binary, sha = runtime.verified_binary(Store(Path(source)))
    monkeypatch.setenv("AMAZONIA_EGIN_BIN", str(binary))
    monkeypatch.setenv("AMAZONIA_EGIN_SHA256", sha)
    calls, pings, activity = mock_provider.requests, [], []
    canary = tmp_path / "must-not-exist"

    def ping(value: str) -> str:
        """Fixture capability."""
        assert activity[-1] == ("tool_started", "ping")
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

    mock_provider.replies.extend([*tool_sequence, "verified", "pending"])
    settings, env = runtime.model_settings("ollama-local:test")
    settings["base_url"] = mock_provider.url + "/v1"
    monkeypatch.setattr(runtime, "model_settings", lambda selection: (settings, env))
    session = EginSession(Store(tmp_path / "state"), "real", "ollama-local:test",
                          "Use the approved tool.", [ping, library])
    reply = session.turn("Check the approved tool", timeout=60, max_steps=8,
                         progress=lambda phase, name: activity.append((phase, name)))
    assert reply["text"] == "verified"
    assert pings == ["test"]
    assert not canary.exists()
    assert len(calls) == 5
    assert [name for phase, name in activity if phase == "tool_finished"] == [
        "ping", "skill_library", "skill_library"]
    assert activity[0] == activity[-1] == ("model_waiting", "")
    assert all(name != "bash" for _, name in activity)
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


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_home_prompt_migration_requires_the_complete_prior_binding(newline):
    """A settled PR #33 chat (written by def6b7b code, tests/fixtures/r38_p35_generate.py)."""
    import hashlib
    from copy import deepcopy
    from pathlib import Path
    from amazonia import egin_runtime as runtime
    fixture = json.loads((Path(__file__).parent / "fixtures" / "r38-p35-pr33-home.json").read_text(encoding="utf-8"))
    original = fixture["records"]["egin_sessions"][fixture["sessions"]["pr33-generic-settled"]["egin_id"]]
    selection = fixture["sessions"]["pr33-generic-settled"]["selection"]
    binary = hashlib.sha256(b"test-only binary placeholder").hexdigest()
    identity = [runtime.EGIN_REVISION, binary, selection, runtime.definition_settings(selection)]
    prompt, marker, environment = original["messages"][0]["content"].partition("\n\n# Environment\n")
    original = deepcopy(original)
    original["messages"][0]["content"] = prompt.replace("\n", newline) + marker + environment
    first = original["messages"][0]
    for change in ({"status": "running"}, {"inflight": True}, {"binding": "different model or binary"}):
        state = deepcopy({**original, **change})
        assert not runtime._upgrade_home_prompt(state, identity, "New scope", "next")
        assert state["messages"] == original["messages"]
    state = deepcopy(original)
    assert not runtime._upgrade_home_prompt(state, [*identity[:3], {**identity[3], "context_limit": 1}],
                                            "New scope", "next")
    assert runtime._upgrade_home_prompt(state, identity, "New scope", "next")
    assert state["previous_definition"]["binding"] == original["binding"] != state["binding"] == "next"
    assert state["previous_definition"]["system_message"] == first
    assert state["previous_definition"]["release"] == "PR33"
    assert state["messages"][1:] == original["messages"][1:]
    assert state["messages"][0]["content"] == "New scope\n\n# Environment\n" + environment


def test_native_eval_command_with_scripted_answers(monkeypatch, mock_provider):
    import os
    from pathlib import Path
    import runpy
    import sys
    import tomllib
    from amazonia import egin_runtime as runtime
    from amazonia.skills import AGENT

    source = os.environ.get("AMAZONIA_EGIN_TEST_STATE")
    if not source:
        pytest.skip("Set AMAZONIA_EGIN_TEST_STATE to the installed Egin state directory")
    cases = [tomllib.loads(path.read_text(encoding="utf-8"))
             for path in sorted(AGENT.joinpath("evals").iterdir(), key=lambda p: p.name)]
    mock_provider.answers.update({
        case["prompt"]: "; ".join(case["expect"] if isinstance(case["expect"], list)
                                  else [case["expect"]])
        for case in cases
    })
    monkeypatch.setattr(runtime, "LOCAL_URL", mock_provider.url)
    script = Path(__file__).resolve().parents[1] / "scripts/evaluate_local.py"
    monkeypatch.setattr(sys, "argv", [str(script), "fixture:local", "--state", source])
    with pytest.raises(SystemExit) as result:
        runpy.run_path(str(script), run_name="__main__")
    assert result.value.code == 0
    assert len(mock_provider.requests) == len(cases)
    assert {m["content"] for req in mock_provider.requests for m in req["messages"]
            if m["role"] == "user"} == set(mock_provider.answers)


def test_real_pinned_egin_byok_chat_tool_roundtrip(tmp_path, monkeypatch, mock_provider):
    """Use the actual native transport, with a GPT-like gateway alias."""
    import os
    from pathlib import Path
    from amazonia import egin_runtime as runtime
    from amazonia.providers import byok_selection, credential_name

    source = os.environ.get("AMAZONIA_EGIN_TEST_STATE")
    if not source:
        pytest.skip("Set AMAZONIA_EGIN_TEST_STATE to the installed Egin state directory")
    binary, sha = runtime.verified_binary(Store(Path(source)))
    monkeypatch.setenv("AMAZONIA_EGIN_BIN", str(binary))
    monkeypatch.setenv("AMAZONIA_EGIN_SHA256", sha)
    selected = byok_selection("chat-completions", mock_provider.url + "/v1", "gpt-6-router")
    monkeypatch.setenv(credential_name(selected), "loopback-test-secret")
    pings = []

    def ping(value: str) -> str:
        """Fixture capability."""
        pings.append(value)
        return "pong"

    mock_provider.replies.extend([("amazonia__ping", {"value": "BYOK"}), "verified"])
    session = EginSession(Store(tmp_path / "state"), "byok-real", selected,
                          "Use only the approved tool.", [ping])
    reply = session.turn("Check the approved tool", timeout=60, max_steps=5)
    assert reply["text"] == "verified" and pings == ["BYOK"]
    assert len(mock_provider.requests) == 2
    assert all(request["model"] == "gpt-6-router" for request in mock_provider.requests)
    assert any(m.get("role") == "tool" for m in mock_provider.requests[-1]["messages"])


def test_reviewed_steering_enters_next_native_step_once(tmp_path, monkeypatch, mock_provider):
    import os
    from pathlib import Path
    from amazonia import egin_runtime as runtime
    source = os.environ.get("AMAZONIA_EGIN_TEST_STATE")
    if not source:
        pytest.skip("Installed Egin required")
    store = Store(tmp_path / "state")
    store.put("runtime", "egin", Store(Path(source)).get("runtime", "egin"))
    monkeypatch.setattr(runtime, "LOCAL_URL", mock_provider.url)
    mock_provider.replies.extend([("amazonia__ping", {"value": "test"}), "Revised answer"])
    acknowledgements = []

    def ping(value: str) -> str:
        """Fixture capability."""
        return value

    def review(last_id):
        assert last_id is None

        def acknowledge():
            saved = store.get("egin_sessions", "steer")
            assert not saved["inflight"] and saved["last_steering_id"] == "reviewed"
            acknowledgements.append(saved["pending_message"])

        return "reviewed", "Consider the second fixture", acknowledge

    agent = EginSession(store, "steer", "ollama-local:test", "", [ping],
                        local_session=True, review_steering=review)
    result = agent.turn("Check the first fixture", timeout=45, max_steps=3)
    assert result["text"] == "Revised answer"
    assert acknowledgements == ["Consider the second fixture"]
    assert len(mock_provider.requests) == 2
    assert "Consider the second fixture" in str(mock_provider.requests[1]["messages"])


def test_r21_slice_caps_an_active_checkpoint_and_does_not_replay(tmp_path, binary):
    store = Store(tmp_path / "state")
    requests = []

    def ping() -> str:
        """Fixture capability."""
        return "pong"

    def runner(*args, **kwargs):
        requests.append(json.loads(kwargs["data"]))
        result = {"status": "running", "messages": [{"role": "user", "content": "original"}],
                  "stats": {}, "events": []}
        return Result(0, json.dumps({"result": result}), "")

    session = EginSession(store, "home", "ollama-local:fixture", "", [ping],
                          runner=runner, local_session=True)
    with pytest.raises(Blocked, match="budget exhausted"):
        session.turn("original", max_steps=1)
    state = store.get("egin_sessions", "home")
    state["remaining"] = 5
    store.put("egin_sessions", "home", state)
    with pytest.raises(Blocked, match="budget exhausted"):
        session.turn(None, max_steps=1, timeout=30, resume_slice=True)
    assert len(requests) == 2 and "message" not in requests[1]
    state = store.get("egin_sessions", "home")
    assert state["remaining"] == 0 and state["status"] == "running"
    store.put("egin_sessions", "home", {**state, "inflight": True})
    with pytest.raises(Blocked, match="interactive reconciliation"):
        session.turn(None, max_steps=1, timeout=30, resume_slice=True)
    assert len(requests) == 2


def test_r21_restricted_capabilities_do_not_dispatch_unlisted_tools():
    from amazonia.egin_bridge import Capabilities, replay_safe_read

    calls = []

    @replay_safe_read
    def action_schema() -> str:
        """Fixture capability."""
        return "schema"

    def propose() -> str:
        """Fixture capability."""
        calls.append("proposed")
        return "pending"

    capabilities = Capabilities([action_schema, propose], allowed_calls={"action_schema"})
    assert capabilities.specs == Capabilities([action_schema, propose]).specs
    with pytest.raises(Blocked, match="interactive terminal"):
        capabilities.invoke("propose", {})
    assert capabilities.invoke("action_schema", {}) == "schema"
    assert calls == [] and capabilities.dispatch_counts[1] == 0
