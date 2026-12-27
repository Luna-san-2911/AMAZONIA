"""R38 P3.4 review: cut outputs that still dispatched a tool, the note to the model, the reply
reserve for the output cap, and phase precedence. Fake `egin step` runner, placeholder
binary, real loopback bridge; no network, model call or credential.
"""
import json
import tomllib
import urllib.request

import pytest

from amazonia import egin_step, providers, route_context, trace
from amazonia.actions import Actions
from amazonia.chat_display import _display_turn
from amazonia.context_window import limits, prepare_step
from amazonia.egin_bridge import replay_safe_read
from amazonia.egin_runtime import EginSession
from amazonia.home import Home
from amazonia.model_profiles import home_prompt
from amazonia.process import Result
from amazonia.setup_steps import _tool_specs
from amazonia.skill_assets import AGENT
from amazonia.storage import Store
from amazonia.task_runtime import finish_turn, task_state

from .test_r38_route_context import NAVIGATOR, OTHERS, PINNED
from .test_r38_route_output import _Terminal

SHIPPED = tomllib.loads(AGENT.joinpath("agent.toml").read_text(encoding="utf-8"))
REFUSAL = "error: arguments are not valid JSON: EOF while parsing a string at line 1 column 19"
NOTE = "Your previous output reached the 8,192-token output limit and was cut off."


@pytest.fixture
def keys(monkeypatch):
    """Placeholder credentials for every route in PINNED (as in test_r38_route_context)."""
    for name in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "OLLAMA_API_KEY"):
        monkeypatch.setenv(name, "test-key")
    for selection in PINNED:
        name = providers.credential_name(providers.credential_scope(selection))
        if name:
            monkeypatch.setenv(name, "test-key")


def note(value: str = "") -> str:
    """Record a value (not a replay-safe read)."""
    return "noted"


@replay_safe_read
def look(value: str = "") -> str:
    """Read a value (replay-safe)."""
    return "seen"


def _assistant(completion, content="", calls=()):
    tool_calls = [{"id": cid, "type": "function", "function": {"name": name, "arguments": args}}
                  for cid, name, args in calls] or None
    return {"type": "assistant", "content": content, "tool_calls": tool_calls, "ms": 3,
            "usage": {"prompt": 40, "cached": 0, "completion": completion, "reasoning": 0}}


def _call(env, name, arguments):
    request = urllib.request.Request(env["AMAZONIA_EGIN_BRIDGE_URL"],
                                     headers={"Authorization": "Bearer " + env["AMAZONIA_EGIN_BRIDGE_TOKEN"]},
                                     data=json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                                      "params": {"name": name, "arguments": arguments}}).encode())
    with urllib.request.urlopen(request, timeout=5) as reply:
        return json.load(reply)["result"]["content"][0]["text"]


def tool_step(name, raw, args, completion=8192):
    """One step whose output calls `name`; args None means Egin refused them (not JSON)."""
    def step(payload, env, messages):
        call = ("c%d" % len(messages), "amazonia__" + name, raw)
        output = REFUSAL if args is None else _call(env, name, args)
        events = [_assistant(completion, calls=[call])]
        if args is not None:
            events += [{"type": "tool_call", "call_id": call[0], "tool": call[1], "args": args},
                       {"type": "tool_result", "call_id": call[0], "tool": call[1], "output": output}]
        messages += [{"role": "assistant", "content": "", "tool_calls": [
            {"id": call[0], "type": "function", "function": {"name": call[1], "arguments": raw}}]},
            {"role": "tool", "tool_call_id": call[0], "content": output}]
        return events, "running"
    return step


def empty_step(payload, env, messages):
    """An all-reasoning cut: no content, no calls; Egin answers with its empty-reply nudge."""
    messages += [{"role": "assistant", "content": "", "reasoning_content": "thinking"},
                 {"role": "user", "content": "Your last reply was empty.", "egin_empty_nudge": True}]
    return [_assistant(8192)], "running"


def reply_step(text="Done.", completion=100):
    def step(payload, env, messages):
        messages.append({"role": "assistant", "content": text})
        return [_assistant(completion, text), {"type": "done", "text": text}], "done"
    return step


def scripted(steps, payloads):
    steps = iter(steps)

    def runner(argv, **kwargs):
        payload = json.loads(kwargs["data"])
        payloads.append(payload)
        messages = list(payload["messages"])
        if "message" in payload:
            messages.append({"role": "user", "content": payload["message"]})
        events, status = next(steps)(payload, kwargs["env"], messages)
        result = {"messages": messages, "events": events, "stats": {"model_calls": 1}, "status": status}
        return Result(0, json.dumps({"result": result}) + "\n", "")
    return runner


def _session(store, selection, steps, payloads, name="cuts"):
    return EginSession(store, name, selection, "Use the tools.", [note, look], runner=scripted(steps, payloads))


# M1: a cut tool call that still ran


@pytest.mark.parametrize("raw, args", [("", {}), ('{"value": "a"}', {"value": "a"})], ids=["blank", "reclosed"])
@pytest.mark.parametrize("tool, safe", [("note", False), ("look", True)])
def test_a_cut_call_that_ran_is_flagged_and_not_completed(tmp_path, keys, binary, raw, args, tool, safe):
    store, payloads = Store(tmp_path / "state"), []
    reply = _session(store, NAVIGATOR, [tool_step(tool, raw, args), reply_step()], payloads).turn("Go", max_steps=3)
    task = reply["task"]
    assert task["cut_tool_calls_dispatched"] == ["amazonia__" + tool]
    assert task.get("cut_unsafe_dispatch", False) is (not safe)
    assert task["phase"] == ("unverified" if safe else "blocked") and "reply_truncated" not in task
    steps = store.get("egin_step_log", "cuts")["steps"]
    assert [s["cut_tool_calls_dispatched"] for s in steps] == [["amazonia__" + tool], []]
    assert trace.build(store, "cuts")["totals"]["cut_tool_calls_dispatched"] == 1
    terminal = _Terminal()
    home = Home(tmp_path / "home", tmp_path / "vault")
    _display_turn(home, "cuts", {**reply, "turn_events": []}, None, Actions(home), terminal)
    notice = [line for line in terminal.lines if "cut off at the model's output limit still ran" in line]
    assert len(notice) == 1 and "amazonia__" + tool in notice[0] and "not complete" in notice[0]
    assert ("/work" in notice[0]) is (not safe)
    assert not any(line.startswith("The last tool failed") for line in terminal.lines)


def test_a_refused_cut_call_is_not_flagged(tmp_path, keys, binary):
    store = Store(tmp_path / "state")
    reply = _session(store, NAVIGATOR, [tool_step("note", '{"value": "unfin', None), reply_step()], []).turn(
        "Go", max_steps=3)
    assert "cut_tool_calls_dispatched" not in reply["task"] and reply["task"]["phase"] == "completed"
    assert [s["cut_tool_calls_dispatched"] for s in store.get("egin_step_log", "cuts")["steps"]] == [[], []]


def test_an_uncut_call_or_a_route_without_a_cap_is_not_flagged(tmp_path, keys, binary):
    store = Store(tmp_path / "state")
    uncut = _session(store, NAVIGATOR, [tool_step("note", "", {}, completion=8191), reply_step()], []).turn(
        "Go", max_steps=3)
    assert "cut_tool_calls_dispatched" not in uncut["task"] and uncut["task"]["phase"] == "completed"
    other = _session(store, OTHERS[0], [tool_step("note", "", {}, completion=10 ** 6), reply_step()], [],
                     name="other").turn("Go", max_steps=3)
    assert "cut_tool_calls_dispatched" not in other["task"]
    assert store.get("egin_step_log", "other")["steps"][0]["cut_tool_calls_dispatched"] is None


# M2: the model is told once


def _notes(payload):
    return [m for m in payload["messages"] if m.get(route_context.CUT_MARK) is not None]


@pytest.mark.parametrize("first", [tool_step("note", '{"value": "unfin', None), empty_step], ids=["call", "reasoning"])
def test_the_next_step_carries_one_note_after_a_cut(tmp_path, keys, binary, first):
    store, payloads = Store(tmp_path / "state"), []
    steps = [first, tool_step("look", "{}", {}, completion=50), reply_step()]
    _session(store, NAVIGATOR, steps, payloads).turn("Go", max_steps=4)
    assert _notes(payloads[0]) == []
    (added,) = _notes(payloads[1])
    assert payloads[1]["messages"][-1] == added and added["role"] == "user"
    assert added["content"].startswith(NOTE) and added[route_context.CUT_MARK] == 8192
    assert _notes(payloads[2]) == [added]  # carried as history, never added twice


def test_a_cut_final_reply_is_noted_before_the_next_request(tmp_path, keys, binary):
    store, payloads = Store(tmp_path / "state"), []
    session = _session(store, NAVIGATOR, [reply_step("Partial", 8192), reply_step()], payloads)
    assert session.turn("Go", max_steps=2)["task"]["reply_truncated"] is True
    binding = store.get("egin_sessions", "cuts")["binding"]
    session.turn("Continue", max_steps=2)
    assert payloads[1]["message"] == "Continue" and payloads[1]["messages"][-1][route_context.CUT_MARK] == 8192
    assert store.get("egin_sessions", "cuts")["binding"] == binding
    assert all(NOTE not in m["content"] for m in payloads[1]["messages"] if m["role"] == "system")


def test_no_note_without_a_pinned_cap(tmp_path, keys, binary):
    store, payloads = Store(tmp_path / "state"), []
    _session(store, OTHERS[0], [empty_step, reply_step()], payloads).turn("Go", max_steps=3)
    assert _notes(payloads[1]) == []


def test_no_note_while_calls_await_results(tmp_path):
    state = {"output_limit": 8192, "events": [_assistant(8192, calls=[("c1", "amazonia__note", "")])]}
    pending = [{"role": "assistant", "content": "", "tool_calls": [{"id": "c1"}]}]
    assert route_context.cut_note(state, pending) is None and "output_cut_noted" not in state


# M3: the reply reserve covers the cap


def test_the_reserve_covers_the_output_cap(tmp_path):
    store, specs = Store(tmp_path), [{"name": "tool"}]
    spec_bytes = len(b'[{"name":"tool"}]')
    assert limits(store, "a:b", {"context_limit": 32768, "max_tokens": 8192}, specs) == (
        32768, (32768 - 8192) * 3 - spec_bytes - 1024)
    assert limits(store, "a:b", {"context_limit": 131072, "max_tokens": 8192}, specs) == (
        131072, (131072 - 8192) * 7 // 4 - spec_bytes - 1024)
    # A cap of more than half a locally lowered limit keeps the ordinary reserve.
    store.put("runtime", "context_limits", {"a:b": {"tokens": 8192}})
    assert limits(store, "a:b", {"context_limit": 32768, "max_tokens": 8192}, [])[1] == (8192 - 1638) * 3 - 2 - 1024


def test_a_capped_32k_navigator_home_session_accepts_a_60kb_request(tmp_path):
    store = Store(tmp_path)
    settings = {**SHIPPED, "max_tokens": 8192}
    window = limits(store, NAVIGATOR, settings, _tool_specs())
    instructions = home_prompt(AGENT.joinpath("instructions.md").read_text(encoding="utf-8").strip(), NAVIGATOR)
    state = {"id": "s", "binding": "b", "messages": [], "events": [], "stats": {},
             "pending_message": "word " * 12000, "turn_event_start": 0}
    step = prepare_step(store, "s", state, window, instructions)
    assert step["message"] == "word " * 12000 and state["context_usage"]["compactions"] == 0


# L5: phase precedence


@pytest.mark.parametrize("cut, phase", [(True, "unverified"), (False, "awaiting_approval")])
def test_a_cut_reply_outranks_a_pending_approval(cut, phase):
    task = task_state("Go", constraints={}, criteria=["reply"])
    task.update(approval_pending=True, last_success="propose")
    state = {"task": task, "output_limit": 8192}
    result = {"status": "done", "events": [_assistant(8192 if cut else 10, "text"), {"type": "done", "text": "text"}]}
    egin_step._mark_cuts(state, result, frozenset(), 0)
    assert finish_turn(state, result) == "text"
    assert task["phase"] == phase and task.get("reply_truncated", False) is cut
