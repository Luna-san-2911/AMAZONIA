"""R38 P2.3: tools without parameters ignore stray arguments instead of rejecting the call.

Found in P2.2: Nemotron calls `run_solution` with `{"filename": ""}`, `{"foo": "bar"}` and
similar; 1,779 of 1,789 calls were rejected. A tool whose schema has no properties now runs
with no arguments, the call is indistinguishable from `{}` downstream (loop detection,
receipts, progress), and the step log records how many keys were ignored without values.
Tools with parameters keep today's checks. The native test is skipped unless
AMAZONIA_EGIN_TEST_STATE names an installed Egin state directory.
"""
import inspect
import json
import os
import sys
from pathlib import Path

import pytest

from amazonia import cli
from amazonia import egin_runtime as runtime
from amazonia.core_tools import create_tools
from amazonia.egin_bridge import Capabilities, rpc
from amazonia.step_log import StepLog
from amazonia.storage import Blocked, Store, digest
from amazonia.task_runtime import task_state
from amazonia.tool_arguments import check_arguments
from amazonia.tool_errors import ArgumentError, ToolError
from amazonia.trace import build, render

SECRET = "sk-noarg-fixture-secret"
HOME_FILE = str(Path.home() / "private-noarg-root" / "solution.py")
NO_PARAMS = {"type": "object", "properties": {}, "required": [], "additionalProperties": False}
RAN = {"status": "ran", "stdout": "ok"}
NOTE = "run_solution takes no parameters; the arguments were ignored and it ran with none."
NOTED = {**RAN, "arguments_ignored": NOTE}

STRAY = [
    {"filename": ""},
    {"foo": "bar"},
    {"content": "", "path": HOME_FILE},
    {"options": {"nested": [1, {"deep": SECRET}]}, "flag": True},
    {"filename": SECRET},
    {SECRET + "/" + HOME_FILE: 1},
]


def call(caps, name, arguments):
    reply = rpc(caps, {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                       "params": {"name": name, "arguments": arguments}})["result"]
    payload = json.loads(reply["content"][0]["text"])
    return reply["isError"], payload["error"] if reply["isError"] else payload


def noarg(calls, *, fail=False):
    def run_solution() -> dict:
        """Run the fixture solution."""
        calls.append(True)
        if fail:
            raise ValueError("fixture failure")
        return {"status": "ran", "stdout": "ok"}
    return run_solution


def with_params(calls):
    def ping(value: int, label: str = "") -> int:
        """Fixture with parameters."""
        calls.append(value)
        return value
    return ping


def defaults_only(calls):
    def history(limit: int = 3) -> int:
        """Fixture whose only parameter is optional."""
        calls.append(limit)
        return limit
    return history


# --- a tool without parameters runs and says that its arguments were ignored -------------

@pytest.mark.parametrize("arguments", STRAY, ids=range(len(STRAY)))
def test_stray_arguments_are_ignored_and_the_tool_runs(arguments):
    calls = []
    caps = Capabilities([noarg(calls)])
    failed, result = call(caps, "run_solution", arguments)
    assert (failed, result) == (False, NOTED)
    assert SECRET not in json.dumps(result) and "private-noarg-root" not in json.dumps(result)
    assert call(caps, "run_solution", {}) == (False, RAN)
    assert calls == [True, True] and caps.dispatch_counts == (2, 2)


def test_the_note_never_overwrites_a_key_and_skips_non_dict_results():
    def run_solution() -> dict:
        """Fixture that already uses the key."""
        return {"arguments_ignored": "tool's own value"}

    def list_code() -> str:
        """Fixture with a text result."""
        return "solution.py"

    def list_rows() -> list:
        """Fixture with a list result."""
        return [{"row": 1}]

    caps = Capabilities([run_solution, list_code, list_rows])
    assert call(caps, "run_solution", {"foo": "bar"}) == (False, {"arguments_ignored": "tool's own value"})
    assert call(caps, "list_code", {"scope": ""}) == (False, "solution.py")
    assert call(caps, "list_rows", {"limit": 3}) == (False, [{"row": 1}])
    assert len(caps.ignored_arguments) == 3


@pytest.mark.parametrize("arguments", [None, "", "   ", "\n\t"], ids=["null", "empty", "spaces", "blank"])
def test_null_and_blank_arguments_count_as_no_arguments_for_a_tool_without_parameters(arguments):
    calls = []
    caps = Capabilities([noarg(calls)])
    assert call(caps, "run_solution", arguments) == (False, NOTED)
    assert calls == [True]


@pytest.mark.parametrize("arguments,form", [
    ("abc", "a JSON string"), (json.dumps({"filename": ""}), "a JSON string"), ([], "a non-object value"),
    ([{"filename": ""}], "a non-object value"), (3, "a non-object value"), (True, "a non-object value"),
])
def test_a_non_empty_non_object_is_still_rejected_with_the_curated_error(arguments, form):
    calls = []
    caps = Capabilities([noarg(calls)])
    failed, error = call(caps, "run_solution", arguments)
    assert failed and error["code"] == "INVALID_ARGUMENTS" and error["field"] == "arguments"
    assert error["message"] == f"Send the arguments of run_solution as a JSON object, not {form}."
    assert calls == [] and caps.ignored_arguments == []


# --- tools with parameters keep exactly today's checks ------------------------------------

def test_tools_with_parameters_still_reject_unknown_keys_with_the_same_message():
    calls = []
    caps = Capabilities([with_params(calls), defaults_only(calls)])
    failed, error = call(caps, "ping", {"value": 1, "foo": "bar"})
    assert failed and error["field"] == "foo" and error["allowed"] == ["value", "label"]
    assert error["message"] == "Unknown parameter for ping; use only the allowed parameter names."
    failed, error = call(caps, "history", {"filename": ""})
    assert failed and error["field"] == "filename" and error["allowed"] == ["limit"]
    assert error["message"] == "Unknown parameter for history; use only the allowed parameter names."
    assert calls == [] and caps.ignored_arguments == []


@pytest.mark.parametrize("arguments,form", [(None, "a non-object value"), ("", "a JSON string"),
                                            ("  ", "a JSON string")])
def test_tools_with_parameters_still_reject_null_and_blank_arguments(arguments, form):
    calls = []
    caps = Capabilities([defaults_only(calls)])
    failed, error = call(caps, "history", arguments)
    assert failed and error["field"] == "arguments"
    assert error["message"] == f"Send the arguments of history as a JSON object, not {form}."
    assert calls == []


# --- downstream, an ignored call is the same call as {} ------------------------------------

def test_ignored_arguments_share_the_no_progress_key_of_an_empty_call():
    caps = Capabilities([noarg([], fail=True)])
    caps.task = task_state("fixture", constraints={}, criteria=["reply"])
    with pytest.raises(ValueError):
        caps.invoke("run_solution", {"filename": ""})
    assert caps.task["last_failure"]["key"] == digest(["run_solution", {}])
    with pytest.raises(ValueError):
        caps.invoke("run_solution", {"foo": "bar"})
    assert caps.task["last_failure"]["count"] == 2
    # A failed call whose arguments were ignored is recorded; the refused calls below are not.
    assert len(caps.ignored_arguments) == 2
    # A third call cannot dodge loop detection by changing the ignored keys.
    for arguments in ({"content": SECRET}, {}, None):
        with pytest.raises(ToolError) as caught:
            caps.invoke("run_solution", arguments)
        assert caught.value.details["code"] == "NO_PROGRESS"
        # There are no arguments to change, so the message does not suggest it.
        assert str(caught.value) == "The same call failed twice. Inspect the evidence before calling it again."
    assert len(caps.ignored_arguments) == 2


def test_no_progress_keeps_its_message_for_tools_with_parameters():
    def ping(value: int) -> int:
        """Fixture that always fails."""
        raise ValueError("fixture failure")

    caps = Capabilities([ping])
    caps.task = task_state("fixture", constraints={}, criteria=["reply"])
    for _ in range(2):
        with pytest.raises(ValueError):
            caps.invoke("ping", {"value": 1})
    with pytest.raises(ToolError) as caught:
        caps.invoke("ping", {"value": 1})
    assert caught.value.details["code"] == "NO_PROGRESS"
    assert str(caught.value) == "The same call failed twice. Inspect the evidence or change the arguments."


def test_receipts_and_progress_see_an_empty_call():
    receipts, outcomes, progress = [], [], []
    caps = Capabilities([noarg([])], progress=lambda phase, name: progress.append((phase, name)))
    caps.receipt = lambda name, key: receipts.append((name, key)) or (lambda *outcome: outcomes.append(outcome))
    for arguments in ({}, {"filename": ""}, {"foo": "bar", "path": HOME_FILE}, None, ""):
        caps.invoke("run_solution", arguments)
    assert receipts == [("run_solution", digest({}))] * 5
    # The receipt digests the tool's own result, before the note is added.
    assert outcomes == [("returned", digest(RAN))] * 5
    assert progress == [("tool_started", "run_solution"), ("tool_finished", "run_solution")] * 5


# --- gates before the call still apply to a call whose arguments are ignored ---------------

def test_stray_argument_calls_count_toward_the_call_budget():
    calls = []
    caps = Capabilities([noarg(calls)])
    for _ in range(64):
        assert call(caps, "run_solution", {"foo": "bar"}) == (False, NOTED)
    failed, error = call(caps, "run_solution", {"foo": "bar"})
    assert failed and error["code"] == "CALL_BUDGET_EXHAUSTED"
    assert len(calls) == 64 and len(caps.ignored_arguments) == 64


def test_a_continuation_slice_still_refuses_a_tool_with_effects():
    calls = []
    caps = Capabilities([noarg(calls)], allowed_calls={"run_solution"})
    failed, error = call(caps, "run_solution", {"foo": 1})
    assert failed and error["code"] == "TERMINAL_REQUIRED"
    assert calls == [] and caps.ignored_arguments == [] and caps.dispatch_counts == (1, 0)


def test_before_unsafe_runs_for_an_ignored_argument_call():
    order = []
    caps = Capabilities([noarg(order)], before_unsafe=lambda: order.append("marker"))
    assert call(caps, "run_solution", {"foo": "bar"}) == (False, NOTED)
    assert order == ["marker", True] and caps.dispatch_counts == (1, 1)


def test_a_call_stopped_in_before_unsafe_is_not_recorded():
    calls = []

    def stop():
        raise Blocked("fixture: the dispatch marker could not be written")

    caps = Capabilities([noarg(calls)], before_unsafe=stop)
    with pytest.raises(Blocked):
        caps.invoke("run_solution", {"foo": "bar"})
    assert calls == [] and caps.ignored_arguments == []


def test_check_arguments_still_rejects_keys_for_a_tool_without_parameters():
    def run_solution() -> dict:
        """Fixture."""
        return {}

    schema = Capabilities([run_solution]).functions["run_solution"][2]
    with pytest.raises(ArgumentError) as caught:
        check_arguments("run_solution", inspect.signature(run_solution), schema, {"foo": "bar"})
    assert caught.value.details["field"] == "foo" and not caught.value.details.get("allowed")
    assert str(caught.value) == "run_solution takes no parameters; call it with an empty object."


def test_schemas_are_unchanged():
    caps = Capabilities([noarg([]), with_params([])])
    assert caps.specs[0] == {"name": "run_solution", "description": "Run the fixture solution.",
                             "inputSchema": NO_PARAMS}
    assert caps.specs[1]["inputSchema"]["additionalProperties"] is False
    listed = rpc(caps, {"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"]
    assert listed == caps.specs


# --- the record: a count of keys and short identifier names, never values ---------------

def test_ignored_arguments_are_recorded_without_values():
    caps = Capabilities([noarg([])])
    for arguments in ({}, {"filename": ""}, {"foo": SECRET, "path": HOME_FILE},
                      {SECRET + "/" + HOME_FILE: 1, "x" * 33: 2, "ok_name": 3}, None, "  "):
        caps.invoke("run_solution", arguments)
    assert caps.ignored_arguments == [
        {"tool": "run_solution", "keys": 1, "names": ["filename"]},
        {"tool": "run_solution", "keys": 2, "names": ["foo", "path"]},
        {"tool": "run_solution", "keys": 3, "names": ["ok_name"]},
        {"tool": "run_solution", "keys": 0, "names": []},
        {"tool": "run_solution", "keys": 0, "names": []},
    ]
    text = json.dumps(caps.ignored_arguments)
    assert SECRET not in text and "private-noarg-root" not in text


def test_the_record_names_at_most_eight_keys():
    caps = Capabilities([noarg([])])
    caps.invoke("run_solution", {f"k{i}": i for i in range(40)})
    assert caps.ignored_arguments == [{"tool": "run_solution", "keys": 40,
                                       "names": [f"k{i}" for i in range(8)]}]


def test_the_step_log_and_trace_show_ignored_arguments(tmp_path):
    store = Store(tmp_path / "state")
    caps = Capabilities([noarg([])])
    log = StepLog(store, "trace", tools=caps.functions, ignored=caps.ignored_arguments)
    caps.invoke("run_solution", {"filename": SECRET})
    for arguments in ({"foo": "bar", "content": HOME_FILE}, {}):
        log.begin({"stats": {}}, {"messages": []})
        caps.invoke("run_solution", arguments)
        log.finish("done", result={"events": [], "stats": {}, "messages": []})
    steps = store.get("egin_step_log", "trace")["steps"]
    # Only calls made during a step belong to it.
    assert steps[0]["ignored_arguments"] == [{"tool": "amazonia__run_solution", "keys": 2,
                                              "names": ["foo", "content"]}]
    assert steps[1]["ignored_arguments"] == []
    report = build(store, "trace")
    assert [row["ignored_arguments"] for row in report["steps"]] == [1, 0]
    assert report["totals"]["ignored_argument_calls"] == 1
    text = render(report) + (store.root / "egin_step_log" / "trace.json").read_text(encoding="utf-8")
    assert "Ignored arguments: 1 call to tools without parameters had their arguments ignored" in text
    assert SECRET not in text and "private-noarg-root" not in text


def test_trace_tolerates_old_and_tampered_records(tmp_path):
    store = Store(tmp_path / "state")
    store.put("egin_step_log", "trace", {"version": 1, "session": "trace", "next": 4,
                                         "capabilities": ["amazonia__run_solution"], "steps": [
        {"step": 1, "status": "done"},
        {"step": 2, "status": "done", "ignored_arguments": "lots"},
        {"step": 3, "status": "done", "ignored_arguments": [
            {"tool": "amazonia__run_solution", "keys": 1, "names": ["filename"]}, SECRET, 7]}]})
    report = build(store, "trace")
    assert [row["ignored_arguments"] for row in report["steps"]] == [None, None, 1]
    assert report["totals"]["ignored_argument_calls"] == 1
    assert SECRET not in render(report) + json.dumps(report)


def test_check_approved_tests_reports_ignored_arguments(tmp_path, monkeypatch):
    """The real project-worker callback, which spends a test round, through the real bridge."""
    from amazonia import project_worker as worker
    from amazonia.process import Result

    root = tmp_path / "work"
    root.mkdir()
    monkeypatch.setattr(worker, "prepare_worktree", lambda *_: {"id": "w-test", "path": str(root)})
    monkeypatch.setattr(worker, "verified_binary", lambda *_: (Path("egin"), "a" * 64))
    monkeypatch.setattr(worker, "git", lambda *a, **k: "clean")
    monkeypatch.setattr(worker, "test_runtime_available", lambda *_: True)
    monkeypatch.setattr(worker, "approved_test", lambda store, tree, argv, *, timeout: Result(0, "ok", ""))
    seen = {}

    class Session:
        def __init__(self, store, session, selection, instructions, functions):
            self.caps = Capabilities(functions)

        def turn(self, prompt, *, timeout, max_steps=30):
            seen["results"] = [self.caps.invoke("check_approved_tests", arguments)
                               for arguments in ({"filename": ""}, {"foo": SECRET})]
            seen["ignored"] = list(self.caps.ignored_arguments)
            return {"text": "code ready", "turn_events": [], "stats": {}}

    monkeypatch.setattr(worker, "EginSession", Session)
    result = worker.run_worker(Store(tmp_path / "state"), project="repo", task_id="task", objective="Fix parser",
                               write=True, model="ollama-local:test", timeout=300, preflight_timeout=60,
                               max_preflight_repairs=1, preflight_tests=[["python", "-m", "pytest"]])
    assert result["preflight"]["passed"]
    note = "check_approved_tests takes no parameters; the arguments were ignored and it ran with none."
    first, second = seen["results"]
    assert first["status"] == "diagnostic" and first["arguments_ignored"] == note
    assert second == {"status": "reserved_for_final_verification", "arguments_ignored": note}
    assert seen["ignored"] == [{"tool": "check_approved_tests", "keys": 1, "names": ["filename"]},
                               {"tool": "check_approved_tests", "keys": 1, "names": ["foo"]}]
    assert SECRET not in json.dumps(seen)


# --- the audit: every capability without parameters gets the same handling --------------

def test_no_home_capability_takes_no_parameters_so_their_checks_are_unchanged():
    specs = Capabilities(create_tools(None, None, "audit")).specs
    assert [s["name"] for s in specs] == ["inspect_status", "read_context", "software_context", "skill_library",
                                          "action_schema", "propose", "action_history", "review_science"]
    assert all(s["inputSchema"]["properties"] for s in specs)


# --- native: the installed Egin binary through the loopback mock provider ---------------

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


def test_native_stray_arguments_run_the_tool_and_reach_the_trace(tmp_path, provider, monkeypatch, capsys):
    provider.replies.extend([("amazonia__run_solution", {"filename": ""}),
                             ("amazonia__run_solution", {"foo": SECRET, "path": HOME_FILE}), "verified"])
    calls = []
    store = Store(tmp_path / "state")
    session = runtime.EginSession(store, "native", "ollama-local:fixture", "Use the tool.", [noarg(calls)])
    assert session.turn("Run it", timeout=60, max_steps=5)["text"] == "verified"
    assert calls == [True, True]
    tool_messages = [m for m in provider.requests[-1]["messages"] if m["role"] == "tool"]
    assert len(tool_messages) == 2 and all(json.loads(m["content"]) == NOTED for m in tool_messages)
    steps = store.get("egin_step_log", "native")["steps"]
    ignored = [entry for step in steps for entry in step["ignored_arguments"]]
    assert ignored == [{"tool": "amazonia__run_solution", "keys": 1, "names": ["filename"]},
                       {"tool": "amazonia__run_solution", "keys": 2, "names": ["foo", "path"]}]
    assert all(step["error_codes"] == [] for step in steps)
    text = (store.root / "egin_step_log" / "native.json").read_text(encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["amazonia", "trace", "native", "--state", str(store.root)])
    assert cli.main() == 0
    text += capsys.readouterr().out
    assert "Ignored arguments: 2 calls" in text
    assert SECRET not in text and "private-noarg-root" not in text
