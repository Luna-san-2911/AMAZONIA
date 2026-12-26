"""R38 P3.4: a per-route output cap (`max_tokens`), truncated outputs, and the model-list guard.

A NEW NaviGator Nemotron checkpoint pins `output_limit` = 8,192 and sends it to Egin as
`max_tokens`, whatever the `model_contexts` record says. A checkpoint without the pin (R37,
or a P3.1 checkpoint created before P3.4) keeps no `max_tokens` and its exact binding; every
other route is unchanged byte for byte. An output whose reported completion tokens reach the
cap counts as cut off (without reported usage nothing can be detected). A cut final reply is
flagged and never reported as complete. Egin refuses a tool call whose arguments are not
valid JSON before dispatch, but runs blank arguments as {}, and a provider may re-close cut
arguments into valid JSON: such a call still runs, and the turn is flagged, not completed.
The model is told once, in an Egin-marked note, that its output was cut. Only the loopback
mock provider is contacted: no network, model call or credential.
"""
import json
import os
import socket
import threading
import tomllib
from pathlib import Path

import pytest

from amazonia import egin_install, egin_runtime, providers, route_context, trace
from amazonia.egin_runtime import EGIN_REVISION, EginSession, model_settings
from amazonia.process import Result, run
from amazonia.skill_assets import AGENT
from amazonia.storage import Blocked, Store, digest

from .test_r38_route_context import NAVIGATOR, NEMOTRON, OTHERS, PINNED, SPECS, _binding, _record, ping

SHIPPED = tomllib.loads(AGENT.joinpath("agent.toml").read_text(encoding="utf-8"))
CUT = "Note: the reply was cut off at the model's output limit"


@pytest.fixture
def keys(monkeypatch):
    """Placeholder credentials for every route in PINNED (as in test_r38_route_context)."""
    for name in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "OLLAMA_API_KEY"):
        monkeypatch.setenv(name, "test-key")
    for selection in PINNED:
        name = providers.credential_name(providers.credential_scope(selection))
        if name:
            monkeypatch.setenv(name, "test-key")


def _runner(seen, completion=100, text="ready"):
    """A fake `egin step`: one model call whose assistant event reports `completion` tokens."""
    def runner(argv, **kwargs):
        payload = json.loads(kwargs["data"])
        seen.append(tomllib.loads((kwargs["cwd"] / "agent.toml").read_text(encoding="utf-8")))
        events = [{"type": "assistant", "content": text, "ms": 5,
                   "usage": {"prompt": 50, "cached": 0, "completion": completion, "reasoning": 0}},
                  {"type": "done", "text": text}]
        result = {"messages": payload["messages"] + [{"role": "assistant", "content": text}],
                  "events": events, "stats": {"model_calls": 1, "completion_tokens": completion},
                  "status": "done"}
        return Result(0, json.dumps({"result": result}) + "\n", "")
    return runner


def _turn(store, selection, seen, text="hello", completion=100, session="out"):
    agent = EginSession(store, session, selection, "Be helpful", [ping], runner=_runner(seen, completion))
    reply = agent.turn(text, max_steps=2)
    return reply, store.get("egin_sessions", session)


def _expected(store, selection, settings):
    return digest([EGIN_REVISION, egin_runtime.verified_binary(store)[1], selection, settings,
                   EginSession(store, "x", selection, "Be helpful", []).instructions, SPECS])


# The table and new sessions


def test_only_navigator_nemotron_has_an_output_limit():
    assert route_context.OUTPUT_LIMITS == {NAVIGATOR: 8192}
    assert "max_tokens" not in SHIPPED and "reasoning_effort" not in SHIPPED


@pytest.mark.parametrize("record", [None, 32768, 262144])
def test_a_new_navigator_session_pins_8192_whatever_the_record(tmp_path, keys, binary, record):
    store = Store(tmp_path / "state")
    if record:
        _record(store, NAVIGATOR, record)
    seen = []
    _, state = _turn(store, NAVIGATOR, seen)
    ceiling = 131072 if record == 262144 else 32768
    assert state["output_limit"] == 8192 and state["context_ceiling"] == ceiling
    assert seen[-1]["max_tokens"] == 8192 and "reasoning_effort" not in seen[-1]
    settings = route_context.with_ceiling(model_settings(NAVIGATOR)[0], ceiling)
    assert state["binding"] == _expected(store, NAVIGATOR, {**settings, "max_tokens": 8192})
    assert state["binding"] != _expected(store, NAVIGATOR, settings)


@pytest.mark.parametrize("selection", OTHERS)
def test_other_routes_keep_byte_identical_settings_and_binding(tmp_path, keys, binary, selection):
    store = Store(tmp_path / "state")
    _record(store, selection, 262144)
    shipped = model_settings(selection)[0]
    settings, pins = route_context.session_settings(store, selection, None, shipped)
    assert settings == shipped and "max_tokens" not in settings and pins == {}
    assert _binding(selection, settings) == PINNED[selection]
    seen = []
    _, state = _turn(store, selection, seen)
    assert "output_limit" not in state and "max_tokens" not in seen[-1]
    assert state["binding"] == _expected(store, selection, shipped)


# Pins


def test_a_p31_checkpoint_without_an_output_pin_keeps_its_binding(tmp_path, keys, binary, monkeypatch):
    """A checkpoint created on this branch by P3.1 (context pin, no output pin)."""
    store = Store(tmp_path / "state")
    _record(store, NAVIGATOR, 262144)
    seen = []
    monkeypatch.setattr(route_context, "OUTPUT_LIMITS", {})
    _, state = _turn(store, NAVIGATOR, seen)
    assert state["context_ceiling"] == 131072 and "output_limit" not in state
    binding = state["binding"]
    monkeypatch.setattr(route_context, "OUTPUT_LIMITS", {NAVIGATOR: 8192})
    reply, after = _turn(store, NAVIGATOR, seen, "again", completion=9000)
    assert after["binding"] == binding and "output_limit" not in after
    assert ["max_tokens" in s for s in seen] == [False, False]
    # No cap was pinned, so a long reply is not called cut off.
    assert "reply_truncated" not in reply["task"] and reply["task"]["phase"] == "completed"


def test_an_unpinned_r37_shaped_checkpoint_keeps_no_max_tokens(tmp_path, keys, binary, monkeypatch):
    store = Store(tmp_path / "state")
    monkeypatch.setattr(route_context, "OUTPUT_LIMITS", {})
    seen = []
    _, state = _turn(store, NAVIGATOR, seen)
    del state["context_ceiling"]
    store.put("egin_sessions", "out", state)
    monkeypatch.setattr(route_context, "OUTPUT_LIMITS", {NAVIGATOR: 8192})
    _record(store, NAVIGATOR, 262144)
    _, after = _turn(store, NAVIGATOR, seen, "again")
    assert after["binding"] == state["binding"] == _expected(store, NAVIGATOR, model_settings(NAVIGATOR)[0])
    assert "output_limit" not in after and "max_tokens" not in seen[-1] and seen[-1]["context_limit"] == 32768


def test_the_previous_release_fixture_has_no_output_pin(tmp_path, keys):
    fixture = json.loads((Path(__file__).parents[1] / "fixtures" /
                          "r38-p31-previous-release-navigator-home.json").read_text(encoding="utf-8"))
    shipped = model_settings(NAVIGATOR)[0]
    settings, pins = route_context.session_settings(Store(tmp_path), NAVIGATOR, fixture["state"], shipped)
    assert settings == shipped and pins == {}


@pytest.mark.parametrize("pinned", [4096, 16384])
def test_a_valid_output_pin_survives_a_change_to_the_table(tmp_path, keys, binary, monkeypatch, pinned):
    store = Store(tmp_path / "state")
    monkeypatch.setitem(route_context.OUTPUT_LIMITS, NAVIGATOR, pinned)
    seen = []
    _, state = _turn(store, NAVIGATOR, seen)
    binding = state["binding"]
    monkeypatch.setitem(route_context.OUTPUT_LIMITS, NAVIGATOR, 8192)
    assert _turn(store, NAVIGATOR, seen, "again")[1]["binding"] == binding
    monkeypatch.delitem(route_context.OUTPUT_LIMITS, NAVIGATOR)
    assert _turn(store, NAVIGATOR, seen, "third")[1]["binding"] == binding
    assert [s["max_tokens"] for s in seen] == [pinned] * 3


@pytest.mark.parametrize("pinned", [8192.0, "8192", True, None, 10 ** 9, 0, -1])
def test_a_corrupt_output_pin_blocks_instead_of_changing_the_binding(tmp_path, keys, binary, pinned):
    store = Store(tmp_path / "state")
    seen = []
    _, state = _turn(store, NAVIGATOR, seen)
    state["output_limit"] = pinned
    store.put("egin_sessions", "out", state)
    with pytest.raises(Blocked, match="Corrupt checkpoint output pin"):
        _turn(store, NAVIGATOR, seen, "again")
    assert len(seen) == 1 and store.get("egin_sessions", "out") == state


# Truncated outputs (fake runner)


@pytest.mark.parametrize("completion, cut", [(8192, True), (8191, False), (100, False)])
def test_a_reply_that_used_the_whole_cap_is_flagged_not_completed(tmp_path, keys, binary, completion, cut):
    store = Store(tmp_path / "state")
    reply, state = _turn(store, NAVIGATOR, [], completion=completion)
    task = reply["task"]
    assert task.get("reply_truncated", False) is cut
    assert task["phase"] == ("unverified" if cut else "completed")
    assert ("reply" in task["pending"]) is cut
    step = store.get("egin_step_log", "out")["steps"][-1]
    assert step["output_truncated"] == int(cut)
    report = trace.build(store, "out")
    assert report["steps"][-1]["output_truncated"] == int(cut)
    assert report["totals"]["truncated_outputs"] == int(cut)
    # The next turn starts normally after a cut-off reply.
    assert _turn(store, NAVIGATOR, [], "go on")[0]["task"]["phase"] == "completed"


def test_routes_without_a_cap_log_no_truncation_count(tmp_path, keys, binary):
    store = Store(tmp_path / "state")
    reply, _ = _turn(store, OTHERS[0], [], completion=300000)
    assert "reply_truncated" not in reply["task"]
    assert store.get("egin_step_log", "out")["steps"][-1]["output_truncated"] is None
    assert trace.build(store, "out")["totals"]["truncated_outputs"] == 0


def test_an_older_step_record_reads_as_unknown(tmp_path):
    store = Store(tmp_path / "state")
    store.put("egin_step_log", "old", {"version": 1, "session": "old", "next": 2, "capabilities": [],
                                       "steps": [{"step": 1, "status": "done", "tools": [], "error_codes": []}]})
    report = trace.build(store, "old")
    assert report["steps"][0]["output_truncated"] is None and report["totals"]["truncated_outputs"] == 0


class _Terminal:
    def __init__(self):
        self.lines, self.replies = [], []

    def line(self, value="", *, style=None):
        self.lines.append(value)

    def reply(self, message):
        self.replies.append(message)


@pytest.mark.parametrize("cut", [True, False])
def test_home_chat_says_the_reply_was_cut_off(tmp_path, cut):
    from amazonia.actions import Actions
    from amazonia.chat_display import _display_turn
    from amazonia.home import Home
    home = Home(tmp_path / "home", tmp_path / "vault")
    terminal = _Terminal()
    task = {"phase": "unverified" if cut else "completed", **({"reply_truncated": True} if cut else {})}
    _display_turn(home, "cut", {"text": "Partial", "task": task, "turn_events": []}, None, Actions(home), terminal)
    assert terminal.replies == ["Partial"]
    assert any(line.startswith(CUT) for line in terminal.lines) is cut


# The model-list lookup stays skipped (static guards)


def test_the_external_mode_patch_still_skips_the_model_list_lookup():
    run_patches = dict(egin_install.PATCHES["src/agent/run.rs"])
    old = "        let info = app.model_info(&cfg.model).await;"
    assert old in run_patches
    assert 'if cfg.tool_style == "external" { None } else { app.model_info(&cfg.model).await }' in run_patches[old]


def test_agent_toml_sets_no_deadline():
    """Egin's low-effort `reasoning_effort` retry of a slow call runs only under a deadline."""
    assert "deadline" not in SHIPPED and "reasoning_effort" not in SHIPPED


def test_agent_toml_keeps_every_other_lookup_path_off():
    """Egin also calls model_info for the independent review (review), image support when
    `vision` is unset, and the helper's usage (helper). Each must stay off in external mode."""
    assert SHIPPED["tool_style"] == "external"
    assert SHIPPED["vision"] is False and SHIPPED["review"] is False and SHIPPED["helper"] is False
    assert SHIPPED["context_limit"] == SHIPPED["context_focus"] == 32768


# Native (installed Egin, loopback mock provider only)


def _native(monkeypatch, mock_provider):
    source = os.environ.get("AMAZONIA_EGIN_TEST_STATE")
    if not source:
        pytest.skip("Set AMAZONIA_EGIN_TEST_STATE to the installed Egin state directory")
    binary, sha = egin_runtime.verified_binary(Store(Path(source)))
    monkeypatch.setenv("AMAZONIA_EGIN_BIN", str(binary))
    monkeypatch.setenv("AMAZONIA_EGIN_SHA256", sha)
    selection = providers.byok_selection("chat-completions", mock_provider.url + "/v1", NEMOTRON)
    monkeypatch.setenv(providers.credential_name(selection), "loopback-secret")
    monkeypatch.setitem(route_context.OUTPUT_LIMITS, selection, 8192)
    return selection


class _Recorder:
    """A local HTTP proxy that records each request line and refuses it; it never connects out."""

    def __init__(self):
        self.lines = []
        self.server = socket.create_server(("127.0.0.1", 0))
        self.url = "http://127.0.0.1:%d" % self.server.getsockname()[1]
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        while True:
            try:
                conn, _ = self.server.accept()
            except OSError:
                return
            with conn:
                conn.settimeout(5)
                try:
                    self.lines.append(conn.recv(4096).split(b"\r\n", 1)[0].decode("latin-1"))
                    conn.sendall(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
                except OSError:
                    pass

    def runner(self, argv, **kwargs):
        proxy = {name: self.url for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY",
                                             "http_proxy", "https_proxy", "all_proxy")}
        proxy.update(NO_PROXY="127.0.0.1,localhost", no_proxy="127.0.0.1,localhost")
        return run(argv, **{**kwargs, "env": {**kwargs["env"], **proxy}})

    def close(self):
        self.server.close()


def test_native_cut_tool_call_is_not_run_and_cut_reply_is_flagged(tmp_path, monkeypatch, mock_provider):
    selection = _native(monkeypatch, mock_provider)
    pings = []

    def note(value: str) -> str:
        """Record a value."""
        pings.append(value)
        return "noted"

    mock_provider.finish = "length"
    mock_provider.usage = {"prompt_tokens": 50, "completion_tokens": 8192, "total_tokens": 8242}
    mock_provider.replies.extend([("amazonia__note", '{"value": "unfinish'), "The answer is"])
    store = Store(tmp_path / "state")
    reply = EginSession(store, "cut", selection, "Use the tool.", [note]).turn("Go", timeout=60, max_steps=4)
    assert pings == []
    assert all(r["max_tokens"] == 8192 and "max_completion_tokens" not in r for r in mock_provider.requests)
    assert all("reasoning_effort" not in r for r in mock_provider.requests)
    refused = [m for m in mock_provider.requests[1]["messages"] if m.get("role") == "tool"]
    assert len(refused) == 1 and "not valid JSON" in refused[0]["content"]
    assert reply["text"] == "The answer is" and reply["task"]["reply_truncated"] is True
    assert reply["task"]["phase"] == "unverified"
    steps = store.get("egin_step_log", "cut")["steps"]
    assert [s["output_truncated"] for s in steps] == [1, 1]
    assert [s["cut_tool_calls_dispatched"] for s in steps] == [[], []]
    assert "cut_tool_calls_dispatched" not in reply["task"]
    assert trace.build(store, "cut")["totals"]["truncated_outputs"] == 2
    # The model was told, once, with Egin's marker key stripped before the call.
    notes = [m for m in mock_provider.requests[1]["messages"] if "8,192-token output limit" in str(m.get("content"))]
    assert len(notes) == 1 and notes[0]["role"] == "user" and set(notes[0]) == {"role", "content"}


def test_native_cut_call_with_blank_arguments_runs_and_is_flagged(tmp_path, monkeypatch, mock_provider):
    selection = _native(monkeypatch, mock_provider)
    pings = []

    def touch() -> str:
        """Change something."""
        pings.append(1)
        return "changed"

    mock_provider.finish = "length"
    mock_provider.usage = {"prompt_tokens": 50, "completion_tokens": 8192, "total_tokens": 8242}
    mock_provider.replies.extend([("amazonia__touch", ""), "Done."])
    store = Store(tmp_path / "state")
    reply = EginSession(store, "blank", selection, "Use the tool.", [touch]).turn("Go", timeout=60, max_steps=4)
    assert pings == [1]
    task = reply["task"]
    assert task["cut_tool_calls_dispatched"] == ["amazonia__touch"] and task["cut_unsafe_dispatch"] is True
    assert task["phase"] == "blocked" and task["reply_truncated"] is True
    steps = store.get("egin_step_log", "blank")["steps"]
    assert steps[0]["cut_tool_calls_dispatched"] == ["amazonia__touch"]
    assert trace.build(store, "blank")["totals"]["cut_tool_calls_dispatched"] == 1


def test_native_step_makes_no_request_but_chat_completions(tmp_path, monkeypatch, mock_provider):
    selection = _native(monkeypatch, mock_provider)
    recorder = _Recorder()
    mock_provider.usage = {"prompt_tokens": 50, "completion_tokens": 12, "total_tokens": 62}
    mock_provider.replies.extend([("amazonia__ping", {}), "verified"])
    try:
        session = EginSession(Store(tmp_path / "state"), "quiet", selection, "Use the tool.", [ping],
                              runner=recorder.runner)
        reply = session.turn("Go", timeout=60, max_steps=4)
    finally:
        recorder.close()
    assert reply["text"] == "verified" and "reply_truncated" not in reply["task"]
    assert mock_provider.paths == [("POST", "/v1/chat/completions")] * 2
    assert recorder.lines == []


def test_native_proxy_recorder_sees_a_lookup_when_one_happens(tmp_path, monkeypatch, mock_provider):
    """Positive control: the same binary and proxy settings, with external mode off, reach the
    proxy for the model-list lookup, so an empty recording above means no lookup was tried."""
    selection = _native(monkeypatch, mock_provider)
    recorder = _Recorder()
    settings, credentials = model_settings(selection)
    settings = {**settings, "tool_style": "bash", "mcp_tools": "all"}
    folder = tmp_path / "agent"
    folder.mkdir()
    egin_runtime._agent_folder(folder, settings, "Answer briefly.")
    (folder / "connections" / "amazonia.toml").unlink()
    mock_provider.replies.append("done")
    env = egin_runtime.step_environment(credentials, "http://127.0.0.1:9/mcp", "unused")
    payload = {"id": "control", "messages": [], "events": [], "stats": {}, "message": "Hi", "calls": 1}
    try:
        recorder.runner([os.environ["AMAZONIA_EGIN_BIN"], "step", str(folder)], cwd=folder, env=env,
                        data=json.dumps(payload) + "\n", timeout=60, limit=16_000_000)
    finally:
        recorder.close()
    assert recorder.lines and all(line.startswith("CONNECT ") for line in recorder.lines)
    assert any("vercel" in line or "you.com" in line for line in recorder.lines)
