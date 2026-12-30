"""Per-step native telemetry beside the checkpoint, and a read-only `amazonia trace`.

Offline: a scripted runner stands in for `egin step`; the native counterpart is in
tests/r38/test_r38_trace.py.
"""
import json
import sys
from pathlib import Path

import pytest

from amazonia import cli
from amazonia.context_window import prepare_step
from amazonia.egin_runtime import EginSession
from amazonia.process import ProcessTimeout, Result
from amazonia.storage import Blocked, Store, checksum
from amazonia.trace import build, render
from amazonia.tool_errors import CODES

SECRET = "sk-trace-fixture-secret"
HOME_FILE = str(Path.home() / "private-trace-root" / "reads.csv")
LEAKS = (SECRET, "private-trace-root", str(Path.home()), json.dumps(str(Path.home()))[1:-1])
ERROR = "error: " + json.dumps({"status": "failed", "error": {
    "code": "INVALID_ARGUMENTS", "message": "Check " + SECRET, "field": HOME_FILE}})
SYSTEM = {"role": "system", "content": "Fixture agent.\n\n# Environment\nWorking directory: " + HOME_FILE}


@pytest.fixture
def binary(tmp_path, monkeypatch):
    path = tmp_path / "egin"
    path.write_text("test-only binary placeholder")
    monkeypatch.setenv("AMAZONIA_EGIN_BIN", str(path))
    monkeypatch.setenv("AMAZONIA_EGIN_SHA256", checksum(path))
    return path


CALL = {"model_calls": 1, "tool_calls": 1, "prompt_tokens": 100, "cached_tokens": 40,
        "completion_tokens": 10, "reasoning_tokens": 3, "cost": 0.0, "wall_ms": 50}


def counters(payload, **change):
    """Egin's cumulative Stats: the step input's counters plus one model call (or `change`)."""
    base = payload["stats"] if isinstance(payload, dict) else {}
    return {k: base.get(k, 0) + change.get(k, v) for k, v in CALL.items()}


def output(events, result):
    lines = [json.dumps({"event": event}) for event in events] + [json.dumps({"result": result})]
    return Result(0, "\n".join(lines) + "\n", "")


def step_result(payload, n, status, stats=None):
    """One model call that makes a failing tool call (secret argument) and, when done, answers."""
    call = {"id": f"c{n}", "type": "function", "function": {
        "name": "amazonia__ping", "arguments": json.dumps({"value": SECRET + HOME_FILE})}}
    messages = (payload["messages"] or [SYSTEM]) + ([{"role": "user", "content": payload["message"]}]
                                                    if "message" in payload else [])
    messages += [{"role": "assistant", "content": "", "reasoning_content": "think " + SECRET, "tool_calls": [call]},
                 {"role": "tool", "tool_call_id": f"c{n}", "content": ERROR}]
    events = [{"type": "assistant", "usage": {"prompt": 100, "cached": 40, "completion": 10, "reasoning": 3},
               "reasoning": "think " + SECRET, "model": "fixture", "ms": 7},
              {"type": "tool_call", "call_id": f"c{n}", "tool": "amazonia__ping", "args": {"value": SECRET + HOME_FILE}},
              {"type": "tool_result", "call_id": f"c{n}", "tool": "amazonia__ping", "output": ERROR}]
    if status == "done":
        messages.append({"role": "assistant", "content": "answer " + SECRET})
        events.append({"type": "done", "text": "answer " + SECRET})
    return output(events, {"messages": messages, "events": events, "status": status,
                           "stats": counters(payload) if stats is None else stats(payload)})


def scripted(*statuses, stats=None):
    """A fake `egin step` runner: one entry per call, a status string or a callable."""
    calls = []

    def runner(argv, **kwargs):
        payload = json.loads(kwargs["data"])
        calls.append(payload)
        item = statuses[len(calls) - 1]
        if callable(item):
            return item(payload, len(calls))
        return step_result(payload, len(calls), item, stats)
    runner.calls = calls
    return runner


def session(store, runner):
    def ping(value: str) -> str:
        """Record one fixture value."""
        return "pong"
    return EginSession(store, "trace", "ollama-local:fixture", "Use the tool.", [ping], runner=runner)


def log_of(store):
    return store.get("egin_step_log", "trace")


def raw(store):
    return (store.root / "egin_step_log" / "trace.json").read_text(encoding="utf-8")


def run_cli(monkeypatch, capsys, *argv):
    monkeypatch.setattr(sys, "argv", ["amazonia", *argv])
    code = cli.main()
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def assert_no_leak(text):
    for leak in LEAKS:
        assert leak not in text, leak


def test_each_step_is_logged_beside_the_checkpoint_with_actual_egin_deltas(tmp_path, binary):
    store = Store(tmp_path / "state")
    reply = session(store, scripted("running", "done")).turn("Check " + SECRET + " " + HOME_FILE, max_steps=3)
    assert reply["text"] == "answer " + SECRET
    log = log_of(store)
    steps = log["steps"]
    assert [s["step"] for s in steps] == [1, 2] and log["next"] == 3
    assert [s["status"] for s in steps] == ["running", "done"]
    for step in steps:
        assert step["usage"] == {"prompt_tokens": 100, "cached_tokens": 40, "completion_tokens": 10,
                                 "reasoning_tokens": 3, "model_calls": 1, "tool_calls": 1, "egin_wall_ms": 50}
        assert step["tools"] == ["amazonia__ping"] and step["error_codes"] == ["INVALID_ARGUMENTS"]
        assert step["tool_results"] == 1 and step["http_status"] is None
        assert step["ended_at"] >= step["started_at"] and step["duration_ms"] >= 0
        assert step["context"]["compacted"] is False
        assert step["context"]["messages_after"] == step["context"]["messages_before"]
        assert len(step["system_message_digest"]) == 16 and step["model_ms"] == 7
    assert steps[0]["context"]["messages_before"] == 0 and steps[1]["context"]["messages_before"] == 4
    assert steps[0]["system_message_changed"] is None and steps[1]["system_message_changed"] is False
    assert_no_leak(raw(store))
    checkpoint = json.dumps(store.get("egin_sessions", "trace"))
    assert "system_message_digest" not in checkpoint and "egin_step_log" not in checkpoint


def test_missing_egin_counters_stay_unavailable_not_zero(tmp_path, binary, monkeypatch, capsys):
    store = Store(tmp_path / "state")
    session(store, scripted("done", stats=lambda payload: {"model_calls": payload["stats"].get("model_calls", 0) + 1})).turn("Check", max_steps=2)
    usage = log_of(store)["steps"][0]["usage"]
    assert usage["model_calls"] == 1 and usage["prompt_tokens"] is None and usage["cached_tokens"] is None
    code, out, _ = run_cli(monkeypatch, capsys, "trace", "trace", "--state", str(store.root), "--json")
    totals = json.loads(out)["totals"]
    assert code == 0 and totals["prompt_tokens"] == "n/a" and totals["model_calls"] == 1


def native_error(payload, n):
    """Egin gave up on the model call: an error event and an `error` result."""
    event = {"type": "error", "message": "model call failed: 503 Service Unavailable: " + SECRET + HOME_FILE}
    return output([event], {"messages": payload["messages"] or [SYSTEM], "events": [event],
                            "status": "error", "stats": counters(payload, model_calls=0, tool_calls=0, prompt_tokens=0,
                                                                 cached_tokens=0, completion_tokens=0,
                                                                 reasoning_tokens=0)})


def timeout(payload, n):
    raise ProcessTimeout("fixture child reaped")


def test_stopped_steps_are_logged_with_the_final_http_status(tmp_path, binary):
    store = Store(tmp_path / "state")
    agent = session(store, scripted(native_error, "done", timeout, timeout))
    assert agent.turn("Check", max_steps=3)["text"] == "answer " + SECRET
    with pytest.raises(Blocked, match="safe checkpoint preserved"):
        agent.turn("Again", max_steps=3)
    steps = log_of(store)["steps"]
    assert [(s["status"], s["reason"]) for s in steps] == [
        ("stopped", "native_error"), ("done", None), ("stopped", "process_timeout"), ("stopped", "process_timeout")]
    assert steps[0]["http_status"] == 503 and steps[0]["usage"]["model_calls"] == 0
    assert steps[0]["usage"]["egin_wall_ms"] == 50
    assert steps[0]["system_message_digest"] == steps[1]["system_message_digest"]
    assert steps[2]["http_status"] is None and set(steps[2]["usage"].values()) == {None}
    assert steps[2]["tools"] == [] and steps[2]["system_message_digest"] == steps[1]["system_message_digest"]
    assert (steps[2]["read_only_dispatches"], steps[2]["unsafe_dispatches"]) == (0, 0)
    assert steps[1]["read_only_dispatches"] is None
    assert_no_leak(raw(store))
    totals = build(store, "trace")["totals"]
    # Two timeouts, no final status seen: the 429 and 5xx counts are unknown, not zero.
    assert totals["steps_ended_by_429"] == "n/a" and totals["steps_ended_by_5xx"] == 1
    assert totals["process_timeout_steps"] == 2
    tail = build(store, "trace", last=2)["totals"]
    assert tail["steps_ended_by_5xx"] == "n/a" and tail["final_http_status"] == {}


def test_a_failing_step_log_never_fails_the_turn(tmp_path, binary):
    store = Store(tmp_path / "state")
    original = store.put

    def put(category, key, value):
        if category == "egin_step_log":
            raise OSError("disk full")
        original(category, key, value)
    store.put = put
    assert session(store, scripted("running", "done")).turn("Check", max_steps=3)["text"] == "answer " + SECRET
    assert store.get("egin_sessions", "trace")["status"] == "done" and log_of(store) is None
    failures = [e for e in store.items("telemetry_events") if e["kind"] == "step_log"]
    assert len(failures) == 2 and failures[0]["status"] == "write_failed:OSError"


def test_a_failing_step_start_never_fails_the_turn(tmp_path, binary, monkeypatch):
    from amazonia import step_log

    def broken(messages):
        raise RuntimeError("digest unavailable")
    monkeypatch.setattr(step_log, "system_digest", broken)
    store = Store(tmp_path / "state")
    assert session(store, scripted("done")).turn("Check", max_steps=2)["text"] == "answer " + SECRET
    statuses = [e["status"] for e in store.items("telemetry_events") if e["kind"] == "step_log"]
    assert statuses == ["begin_failed:RuntimeError"] and log_of(store) is None


def test_the_step_log_keeps_only_the_newest_steps(tmp_path, binary, monkeypatch):
    from amazonia import step_log
    monkeypatch.setattr(step_log, "CAP", 3)
    store = Store(tmp_path / "state")
    session(store, scripted("running", "running", "running", "running", "done")).turn("Check", max_steps=6)
    log = log_of(store)
    assert [s["step"] for s in log["steps"]] == [3, 4, 5] and log["next"] == 6


def oversized(payload, n):
    """A step whose tool output overflows a small context window."""
    result = json.loads(step_result(payload, n, "running").stdout.splitlines()[-1])["result"]
    result["messages"][-1]["content"] = "x" * 12000
    return output(result["events"], result)


def test_a_compacting_step_is_logged_with_its_sizes(tmp_path, binary, monkeypatch, capsys):
    store = Store(tmp_path / "state")
    store.put("runtime", "context_limits", {"ollama-local:fixture": {"tokens": 4096, "reply_tokens": 600}})
    session(store, scripted(oversized, "done")).turn("Check", max_steps=3)
    first, second = log_of(store)["steps"]
    assert first["context"]["compacted"] is False and second["context"]["compacted"] is True
    assert second["context"]["bytes_after"] < second["context"]["bytes_before"]
    assert second["context"]["messages_before"] == 4 and second["context"]["omitted_observations"] == 0
    assert store.get("egin_sessions", "trace")["context_usage"]["compactions"] == 1
    code, out, _ = run_cli(monkeypatch, capsys, "trace", "trace", "--state", str(store.root), "--json")
    totals = json.loads(out)["totals"]
    assert totals["compactions"] == 1 and totals["compaction_bytes_removed"] > 0


def test_stripping_earlier_reasoning_is_logged_apart_from_compaction(tmp_path, binary, monkeypatch, capsys):
    store = Store(tmp_path / "state")
    agent = session(store, scripted("done", "done"))
    agent.turn("Check", max_steps=3)
    agent.turn("Check again", max_steps=3)
    first, second = log_of(store)["steps"]
    assert first["context"]["reasoning_stripped"] == 0 and second["context"]["reasoning_stripped"] == 1
    assert second["context"]["reasoning_bytes_removed"] == len(("think " + SECRET).encode("utf-8"))
    assert second["context"]["compacted"] is False and second["context"]["exchanges_dropped"] == 0
    assert second["context"]["bytes_stripped"] == second["context"]["bytes_before"] - second["context"]["bytes_after"]
    code, out, _ = run_cli(monkeypatch, capsys, "trace", "trace", "--state", str(store.root), "--json")
    totals = json.loads(out)["totals"]
    assert totals["reasoning_bytes_stripped"] == second["context"]["reasoning_bytes_removed"]
    assert totals["compaction_bytes_removed"] == 0
    assert_no_leak(out)


def pressured_state():
    messages = [{"role": "system", "content": "keep"}, {"role": "user", "content": "Objective"}]
    for i in range(4):
        messages += [{"role": "assistant", "content": "", "tool_calls": [{"id": str(i), "function": {"name": "t"}}]},
                     {"role": "tool", "tool_call_id": str(i), "content": "x" * 15000}]
    return {"id": "one", "binding": "pin", "events": [], "stats": {}, "task": {}, "messages": messages}


@pytest.mark.parametrize("budget", [12000, 400000], ids=["compacted", "untouched"])
def test_observing_prepare_step_never_changes_its_output(tmp_path, budget):
    plain, observed, seen = pressured_state(), pressured_state(), {}
    expected = prepare_step(Store(tmp_path / "a"), "s", plain, (32768, budget), "sys")
    assert prepare_step(Store(tmp_path / "b"), "s", observed, (32768, budget), "sys", observe=seen) == expected
    assert observed == plain
    assert seen["compacted"] is (budget == 12000) and seen["messages_before"] == 10
    assert seen["messages_after"] == len(expected["messages"])
    assert (seen["bytes_after"] < seen["bytes_before"]) is (budget == 12000)


def test_trace_prints_logged_steps_and_totals_without_content(tmp_path, binary, monkeypatch, capsys):
    store = Store(tmp_path / "state")
    session(store, scripted(native_error, "running", "done")).turn("Check " + SECRET + HOME_FILE, max_steps=4)
    code, out, err = run_cli(monkeypatch, capsys, "trace", "trace", "--state", str(store.root))
    assert code == 0 and not err
    assert "3 logged steps" in out and "INVALID_ARGUMENTS" in out and "native_error" in out
    assert "Egin gave up on: 503 x1 (429: n/a, 5xx: 1)" in out
    assert "ends as process_timeout with no status, otherwise as native_error" in out
    assert "(0 process_timeout steps here)" in out
    assert "System message: changed in 0 of 2 comparable steps" in out and "reas_t" in out
    assert_no_leak(out)
    code, out, _ = run_cli(monkeypatch, capsys, "trace", "trace", "--state", str(store.root), "--json")
    report = json.loads(out)
    assert report["mode"] == "logged" and len(report["steps"]) == 3
    totals = report["totals"]
    assert totals["prompt_tokens"] == 200 and totals["cached_tokens"] == 80 and totals["reasoning_tokens"] == 6
    assert totals["tool_errors_by_code"] == {"INVALID_ARGUMENTS": 2} and totals["tool_error_rate"] == 1.0
    assert totals["stopped_steps"] == 1 and totals["final_http_status"] == {"503": 1}
    assert totals["steps_ended_by_429"] == "n/a" and totals["steps_ended_by_5xx"] == 1
    assert totals["system_message_changes"] == 0 and totals["compactions"] == 0 and totals["model_ms"] == 14
    assert report["unavailable"]["http_retries_inside_a_step"]
    assert_no_leak(out)
    code, out, _ = run_cli(monkeypatch, capsys, "trace", "trace", "--state", str(store.root), "--json", "--last", "1")
    assert [s["step"] for s in json.loads(out)["steps"]] == [3]
    code, out, _ = run_cli(monkeypatch, capsys, "trace", "trace", "--state", str(store.root), "--last", "1")
    assert "Totals (last 1): 1 steps" in out and "Egin gave up on: none seen (429: n/a, 5xx: n/a)" in out
    code, out, _ = run_cli(monkeypatch, capsys, "trace", "trace", "--state", str(store.root), "--last", "3")
    assert "Totals: 3 steps" in out and "Totals (last" not in out


KEY = "sk-ant-api03-AbC_dEf-123456"
KEY_TOOL = "amazonia__sk_ant_api03_AbCdEf123456"
KEY_CODE = "error: " + json.dumps({"status": "failed", "error": {"code": KEY, "message": "x"}})
REFUSED = "error: " + json.dumps({"status": "failed", "error": {"code": "TOOL_NOT_AUTHORIZED", "message": "x"}})


def legacy_checkpoint(store):
    """A checkpoint from before step telemetry existed: no step log, an interactive alias and two model calls."""
    def tool(call, name, output, at):
        return [{"type": "tool_call", "call_id": call, "tool": name, "args": {"path": HOME_FILE}, "at": at},
                {"type": "tool_result", "call_id": call, "tool": name, "output": output, "at": at + 40}]
    events = [{"type": "user", "text": SECRET},
              {"type": "assistant", "usage": {"prompt": 900, "cached": 0, "completion": 30, "reasoning": 12},
               "reasoning": "deliberate " + SECRET, "model": "nemotron-fixture", "at": 1_700_000_000_000, "ms": 1500},
              *tool("r1", "amazonia__read_context", ERROR, 1_700_000_000_100),
              *tool("r2", "bash", "error: tool not authorized " + HOME_FILE, 1_700_000_000_200),
              *tool("r3", KEY_TOOL, REFUSED, 1_700_000_000_300),
              *tool("r4", "amazonia__inspect_status", KEY_CODE, 1_700_000_000_400),
              {"type": "assistant", "usage": {"prompt": 1000, "cached": 0, "completion": 20, "reasoning": 0},
               "model": "nemotron-fixture", "at": 1_700_000_002_000, "ms": 900},
              {"type": "done", "text": "answer " + SECRET}]
    store.put("egin_sessions", "chat-legacy", {
        "id": "chat-legacy", "status": "done", "events": events, "stats": counters(None),
        "messages": [SYSTEM, {"role": "user", "content": SECRET + HOME_FILE}],
        "context_usage": {"compactions": 1}})
    store.put("interactive_sessions", "legacy", {"session": "legacy", "egin_id": "chat-legacy", "model": "m"})


def test_trace_reconstructs_a_session_without_a_step_log(tmp_path, monkeypatch, capsys):
    store = Store(tmp_path / "state")
    legacy_checkpoint(store)
    code, out, _ = run_cli(monkeypatch, capsys, "trace", "legacy", "--state", str(store.root))
    assert code == 0 and "reconstructed from checkpoint: Egin model-call and tool times only" in out
    assert "INVALID_ARGUMENTS" in out and "unparsed" in out and "model 2400 ms, tools 160 ms" in out
    assert_no_leak(out)
    assert "sk-ant" not in out and "sk_ant" not in out
    code, out, _ = run_cli(monkeypatch, capsys, "trace", "legacy", "--state", str(store.root), "--json")
    report = json.loads(out)
    assert report["mode"] == "reconstructed" and report["checkpoint"] == "chat-legacy"
    first, second = report["steps"]
    assert [first["prompt_tokens"], second["prompt_tokens"]] == [900, 1000]
    assert (first["model_ms"], first["tool_ms"], second["model_ms"], second["tool_ms"]) == (1500, 160, 900, None)
    assert first["ended"] and report["totals"]["model_ms"] == 2400 and report["totals"]["tool_ms"] == 160
    # A refused, model-invented capability name and a key-shaped code never survive.
    assert first["tools"] == ["amazonia__read_context", "bash", "other", "other"]
    assert first["reasoning_bytes"] == len("deliberate " + SECRET)
    assert second["error_codes"] == [] and report["totals"]["compactions"] == 1
    assert report["totals"]["tool_errors_by_code"] == {
        "INVALID_ARGUMENTS": 1, "TOOL_NOT_AUTHORIZED": 1, "other": 1, "unparsed": 1}
    assert "step_wall_time" in report["unavailable"] and "timings" not in report["unavailable"]
    assert_no_leak(out)
    assert "sk-ant" not in out and "sk_ant" not in out


def key_shaped(payload, n):
    """A model-invented, key-shaped tool name and a key-shaped error code."""
    events = [{"type": "assistant", "usage": {}, "ms": 3},
              {"type": "tool_call", "call_id": "k", "tool": KEY_TOOL, "args": {}},
              {"type": "tool_result", "call_id": "k", "tool": KEY_TOOL, "output": KEY_CODE},
              {"type": "tool_call", "call_id": "p", "tool": "amazonia__ping", "args": {}},
              {"type": "tool_result", "call_id": "p", "tool": "amazonia__ping", "output": "pong"},
              {"type": "done", "text": "answer"}]
    return output(events, {"messages": payload["messages"] or [SYSTEM], "events": events, "status": "done",
                           "stats": counters(payload)})


def test_key_shaped_tool_names_and_codes_never_reach_the_log(tmp_path, binary, monkeypatch, capsys):
    store = Store(tmp_path / "state")
    session(store, scripted(key_shaped)).turn("Check", max_steps=2)
    step = log_of(store)["steps"][0]
    assert step["tools"] == ["other", "amazonia__ping"] and step["error_codes"] == ["other"]
    code, out, _ = run_cli(monkeypatch, capsys, "trace", "trace", "--state", str(store.root))
    for text in (raw(store), out):
        assert "sk-ant" not in text and "sk_ant" not in text


def test_error_codes_are_the_closed_tool_error_set():
    import re
    source = "".join(p.read_text(encoding="utf-8") for p in (Path(__file__).resolve().parents[1] / "src" / "amazonia").rglob("*.py"))
    assert set(re.findall(r'ToolError\(\s*"([A-Z_]+)"', source)) == CODES
    assert "ArgumentError" in source and "INVALID_ARGUMENTS" in CODES


def tree(root):
    return {str(p.relative_to(root)): p.read_bytes() if p.is_file() else None for p in sorted(root.rglob("*"))}


def test_trace_is_read_only(tmp_path, binary, monkeypatch, capsys):
    store = Store(tmp_path / "state")
    session(store, scripted("done")).turn("Check", max_steps=2)
    legacy_checkpoint(store)
    before = tree(store.root)
    for argv in (["trace"], ["trace", "--json"], ["legacy"], ["legacy", "--json", "--last", "1"], ["missing"]):
        run_cli(monkeypatch, capsys, "trace", *argv, "--state", str(store.root))
    assert tree(store.root) == before
    assert run_cli(monkeypatch, capsys, "trace", "trace", "--state", str(tmp_path / "absent"))[0] == 1
    assert not (tmp_path / "absent").exists()


def test_trace_names_how_to_find_sessions(tmp_path, monkeypatch, capsys):
    store = Store(tmp_path / "state")
    code, out, err = run_cli(monkeypatch, capsys, "trace", "nobody", "--state", str(store.root))
    assert code == 1 and not out and "amazonia sessions" in err and "nobody" in err
    store.put("interactive_sessions", "fresh", {"session": "fresh", "egin_id": "chat-fresh", "model": "m"})
    code, out, err = run_cli(monkeypatch, capsys, "trace", "fresh", "--state", str(store.root))
    assert code == 1 and "has not run a model step yet" in err


def bridge_call(env, name):
    """Dispatch one capability through the turn's real MCP bridge, as Egin would."""
    import urllib.request
    request = urllib.request.Request(env["AMAZONIA_EGIN_BRIDGE_URL"],
                                     headers={"Authorization": "Bearer " + env["AMAZONIA_EGIN_BRIDGE_TOKEN"]},
                                     data=json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                                      "params": {"name": name}}).encode())
    with urllib.request.urlopen(request, timeout=3) as reply:
        assert not json.load(reply)["result"]["isError"]


def test_an_unsafe_dispatch_then_a_timeout_keeps_the_error_and_logs_the_step(tmp_path, binary):
    def change() -> str:
        """Not replay-safe."""
        return "applied"

    def runner(argv, **kwargs):
        bridge_call(kwargs["env"], "change")
        raise ProcessTimeout("fixture child reaped")

    store = Store(tmp_path / "state")
    agent = EginSession(store, "trace", "ollama-local:fixture", "Use the tool.", [change], runner=runner)
    with pytest.raises(Blocked) as caught:
        agent.turn("Check", max_steps=3)
    assert str(caught.value) == "Egin stopped after a capability dispatch; reconcile the interrupted step"
    assert isinstance(caught.value.__cause__, ProcessTimeout)
    assert store.get("egin_sessions", "trace")["inflight"]
    (step,) = log_of(store)["steps"]
    assert (step["status"], step["reason"], step["read_only_dispatches"], step["unsafe_dispatches"]) == (
        "stopped_unreconciled", "process_timeout", 0, 1)


def failing_log(store):
    original = store.put

    def put(category, key, value):
        if category == "egin_step_log":
            raise OSError("disk full")
        original(category, key, value)
    store.put = put


@pytest.mark.parametrize("log_works", [True, False], ids=["log", "failing-log"])
def test_a_step_ending_in_another_exception_is_logged_and_reraised_unchanged(tmp_path, binary, log_works):
    error = Blocked("interrupted")

    def runner(argv, **kwargs):
        raise error

    store = Store(tmp_path / "state")
    if not log_works:
        failing_log(store)
    with pytest.raises(Blocked) as caught:
        session(store, runner).turn("Check", max_steps=3)
    assert caught.value is error and store.get("egin_sessions", "trace")["inflight"]
    if log_works:
        (step,) = log_of(store)["steps"]
        assert (step["status"], step["reason"]) == ("failed", "Blocked")
    else:
        assert log_of(store) is None


def test_a_failing_log_leaves_the_checkpoint_bytes_unchanged(tmp_path, binary, monkeypatch):
    import time
    import uuid
    monkeypatch.setattr(time, "time", lambda: 1_700_000_000.0)
    monkeypatch.setattr(uuid, "uuid4", lambda: uuid.UUID(int=7))
    paths = []
    for name, broken in (("working", False), ("broken", True)):
        store = Store(tmp_path / name)
        if broken:
            failing_log(store)
        assert session(store, scripted(timeout, "done")).turn("Check", max_steps=3)["text"] == "answer " + SECRET
        paths.append(store.path("egin_sessions", "trace"))
    assert log_of(Store(tmp_path / "working")) and log_of(Store(tmp_path / "broken")) is None
    assert paths[0].read_bytes() == paths[1].read_bytes()


def test_each_log_write_follows_its_checkpoint_write(tmp_path, binary):
    store, order = Store(tmp_path / "state"), []
    original, base = store.put, scripted(timeout, "done")

    def put(category, key, value):
        if category in ("egin_sessions", "egin_step_log"):
            order.append(category)
        original(category, key, value)

    def runner(argv, **kwargs):
        order.append("runner")
        return base(argv, **kwargs)
    store.put = put
    session(store, runner).turn("Check", max_steps=3)
    assert "egin_step_log" not in order[:order.index("runner")]
    logs = [i for i, category in enumerate(order) if category == "egin_step_log"]
    assert len(logs) == 2
    start = 0
    for end in logs:
        window = order[start:end]
        # intent write, model call, checkpoint write, then the log write
        assert window.count("runner") == 1 and window[-1] == "egin_sessions"
        assert window[window.index("runner") - 1] == "egin_sessions"
        start = end + 1


def no_answer(payload, n):
    """Egin says done, but without the `done` event AMAZONIA requires."""
    result = json.loads(step_result(payload, n, "done").stdout.splitlines()[-1])["result"]
    result["events"] = [e for e in result["events"] if e["type"] != "done"]
    return output(result["events"], result)


def test_a_completion_amazonia_rejects_is_logged_as_failed_with_its_usage(tmp_path, binary, monkeypatch):
    from amazonia import egin_step
    raised, original = [], egin_step.finish_turn

    def spy(state, result):
        try:
            return original(state, result)
        except Exception as exc:
            raised.append(exc)
            raise
    monkeypatch.setattr(egin_step, "finish_turn", spy)
    store, saved = Store(tmp_path / "state"), []
    runner = scripted(no_answer)

    def recording(argv, **kwargs):
        saved.append(store.path("egin_sessions", "trace").read_bytes())
        return runner(argv, **kwargs)
    with pytest.raises(Blocked, match="lacks a confirmed answer") as caught:
        session(store, recording).turn("Check", max_steps=2)
    assert raised == [caught.value]
    # As before: nothing after the intent write reaches the checkpoint.
    assert store.path("egin_sessions", "trace").read_bytes() == saved[0]
    (step,) = log_of(store)["steps"]
    assert (step["status"], step["reason"]) == ("failed", "Blocked")
    assert step["usage"]["prompt_tokens"] == 100 and step["usage"]["reasoning_tokens"] == 3
    assert step["tools"] == ["amazonia__ping"] and step["error_codes"] == ["INVALID_ARGUMENTS"]


def test_a_stopped_step_whose_recovery_fails_is_logged_as_failed(tmp_path, binary, monkeypatch):
    from amazonia import egin_step
    error, original = RuntimeError("task record unavailable"), egin_step.advance

    def advance(task, phase, **kwargs):
        if phase == "recovering":
            raise error
        return original(task, phase, **kwargs)
    monkeypatch.setattr(egin_step, "advance", advance)
    store = Store(tmp_path / "state")
    with pytest.raises(RuntimeError) as caught:
        session(store, scripted(timeout)).turn("Check", max_steps=2)
    assert caught.value is error and store.get("egin_sessions", "trace")["inflight"]
    (step,) = log_of(store)["steps"]
    assert (step["status"], step["reason"], step["read_only_dispatches"]) == ("failed", "RuntimeError", 0)


def test_trace_survives_impossible_event_times(tmp_path):
    from amazonia import trace
    assert trace._iso(10.0 ** 20) is None and trace._iso(None) is None
    assert trace._iso(0.001) is None or trace._iso(0.001).startswith(("1969", "1970"))
    store = Store(tmp_path / "state")
    events = [{"type": "assistant", "usage": {}, "at": 1, "ms": 2},
              {"type": "assistant", "usage": {}, "at": 10 ** 20, "ms": 3}]
    store.put("egin_sessions", "odd", {"status": "done", "events": events})
    rows = build(store, "odd")["steps"]
    assert rows[1]["ended"] is None and [row["model_ms"] for row in rows] == [2, 3]
    assert "Trace of session odd" in trace.render(build(store, "odd"))


def test_trace_rechecks_a_tampered_log(tmp_path):
    store = Store(tmp_path / "state")
    steps = [{"step": 1, "status": KEY, "reason": KEY, "tools": ["amazonia__ping", KEY_TOOL, "bash", 7],
              "error_codes": [KEY, "INVALID_ARGUMENTS"], "usage": {}, "context": {"compacted": KEY}},
             {"step": 2, "status": "failed", "reason": "OSError", "tools": [], "error_codes": []}]
    store.put("egin_step_log", "trace", {"capabilities": ["ping"], "steps": steps})
    report = build(store, "trace")
    first, second = report["steps"]
    assert (first["status"], first["reason"]) == ("other", "other")
    assert first["tools"] == ["amazonia__ping", "other", "bash", "other"]
    assert first["error_codes"] == ["other", "INVALID_ARGUMENTS"] and first["context"] is None
    assert (second["status"], second["reason"]) == ("failed", "OSError")
    text = json.dumps(report) + render(report)
    assert "sk-ant" not in text and "sk_ant" not in text
