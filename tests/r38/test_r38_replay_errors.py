"""Stage A: recorded failing tool calls replayed through the capability bridge (argument-error behavior targets).

Argument sets are replayed from recorded Home and benchmark checkpoints (tool_call
arguments paired by call_id with an ``error:`` tool_result), with host names, IPs,
project names and paths replaced by placeholders. Each xfail case encodes the target
behaviour of a later implementation task; strict xfail turns an unexpected pass into a failure,
so the marker must be removed when the task lands.

Expected argument-error shape: a single offending field is reported as ``error["field"]`` (a
ToolError detail); allowed values and did-you-mean suggestions may appear in the
message or any other detail key, including ``suggested_tools``.
"""
import json
import re

import pytest

from amazonia.actions import Actions
from amazonia.core_tools import create_tools
from amazonia.egin_bridge import Capabilities, replay_safe_read
from amazonia.task_runtime import task_state


def explanation(error):
    """Everything the model can read beyond the error code and retry flag."""
    return json.dumps({k: v for k, v in error.items() if k not in {"code", "retryable"}},
                      ensure_ascii=False)


def mentions(error, *words):
    text = explanation(error)
    return any(re.search(r"\b" + re.escape(word) + r"\b", text) for word in words)


# (case id, Home tool, recorded arguments, acceptable fields, words; each word group needs one match)
RECORDED = [
    ("campaign-scope-without-host", "inspect_status",
     {"campaign": "campaign-1", "scope": "campaign"}, {"host"}, []),
    ("input-scope-without-host", "inspect_status",
     {"campaign": "campaign-1", "scope": "input"}, {"host", "key"}, []),
    ("input-scope-without-key", "inspect_status", {"host": "host-1", "scope": "input"}, {"key"}, []),
    ("host-scope-without-host", "inspect_status", {"scope": "host"}, {"host"}, []),
    ("autonomous-project-key-without-host", "inspect_status",
     {"key": "project-1", "scope": "autonomous_project"}, {"host", "campaign", "key"}, []),
    # Prompt-induced in a benchmark run (not a Nemotron Home call): a scope typo.
    ("prompt-induced-scope-intent", "inspect_status",
     {"key": "scheduler_request", "scope": "intent"}, {"scope"}, [["input"]]),
    ("focus-without-project", "read_context", {"scope": "focus"}, {"project"}, []),
    ("focus-query-without-project", "read_context",
     {"query": "short status", "scope": "focus"}, {"project"}, []),
    ("scope-sentence", "read_context",
     {"project": "project-1", "query": "read plan", "scope": "scope brief and query plan"},
     {"scope"}, [["brief"]]),
    ("missing-required-scope", "read_context", {}, {"scope"}, []),
    ("environments-without-requirements", "software_context",
     {"scope": "environments"}, {"tool_requirements"}, []),
    ("unknown-history-parameter", "action_history", {"limit": 10, "scope": "recent"}, {"limit"}, []),
    ("history-result-unknown-id", "action_history", {"scope": "result", "proposal_id": "p-unknown"},
     {"proposal_id"}, []),
    ("action-ssh_connect", "action_schema", {"action": "ssh_connect"}, {"action"},
     [["register_host", "terminal"]]),
    ("action-connect_ssh", "action_schema", {"action": "connect_ssh"}, {"action"},
     [["register_host", "terminal"]]),
    ("action-host", "action_schema", {"action": "host"}, {"action"}, [["register_host"]]),
]


@pytest.mark.parametrize("tool,arguments,fields,groups", [c[1:] for c in RECORDED],
                         ids=[c[0] for c in RECORDED])
def test_recorded_home_failure_names_the_problem(core_call, tool, arguments, fields, groups):
    failed, error = core_call(tool, arguments)
    assert failed and error.get("field") in fields, error
    for words in groups:
        assert mentions(error, *words), (words, error)


@pytest.mark.parametrize("scope,operation,field", [
    ("autonomous_project", "project_status", "project"), ("campaign", "campaign", "id")])
def test_recorded_key_alias_is_accepted_or_corrected(core_call, remote, scope, operation, field):
    failed, payload = core_call("inspect_status", {"host": "host-1", "key": "item-1", "scope": scope})
    if failed:
        assert payload.get("field") in {"key", "campaign"} and mentions(payload, "campaign"), payload
    else:
        assert remote.requests[-1] == (operation, {field: "item-1"})


@pytest.mark.parametrize("host,profile,expected", [
    ("host-2", None, "host"), ("host-1", {}, "discovery")])
def test_harness_raise_site_uses_a_curated_error(core_call, remote, host, profile, expected):
    if profile is not None:
        remote.replies["profile"] = profile
    failed, error = core_call("inspect_status", {"host": host, "scope": "host"})
    assert failed and expected in error["message"].lower(), error


# Benchmark worker tools fail the same way at the bridge; the shapes mirror recorded calls.
@replay_safe_read
def list_code() -> str:
    """List workspace paths."""
    return "solution.py"


@replay_safe_read
def read_prerequisite_report(task: str, page: int = 0) -> dict:
    """Read a page of a prerequisite report."""
    return {"task": task, "page": page}


def run_solution() -> dict:
    """Run the saved solution."""
    return {"status": "ran"}


def worker_caps():
    return Capabilities([list_code, read_prerequisite_report, run_solution])


# no-argument tool behavior: a tool without parameters ignores these recorded stray arguments, runs and says so.
NOTE = "run_solution takes no parameters; the arguments were ignored and it ran with none."
ZERO_ARG = [
    ("zero-arg-scope", "list_code", {"scope": ""}, "solution.py"),
    ("zero-arg-content", "run_solution", {"content": ""}, {"status": "ran", "arguments_ignored": NOTE}),
    ("zero-arg-limit", "run_solution", {"limit": "120"}, {"status": "ran", "arguments_ignored": NOTE}),
]


@pytest.mark.parametrize("tool,arguments,result", [c[1:] for c in ZERO_ARG], ids=[c[0] for c in ZERO_ARG])
def test_recorded_zero_argument_call_runs(rpc_call, tool, arguments, result):
    caps = worker_caps()
    assert rpc_call(caps, tool, arguments) == (False, result)
    assert caps.ignored_arguments == [{"tool": tool, "keys": 1, "names": list(arguments)}]


WORKER = [
    ("unknown-page_start", "read_prerequisite_report", {"page_start": "0", "task": "producer"}, "page_start"),
    ("string-for-integer", "read_prerequisite_report", {"page": "zero", "task": "producer"}, "page"),
    ("missing-required-task", "read_prerequisite_report", {}, "task"),
]


@pytest.mark.parametrize("tool,arguments,field", [c[1:] for c in WORKER], ids=[c[0] for c in WORKER])
def test_recorded_worker_call_names_the_field(rpc_call, tool, arguments, field):
    failed, error = rpc_call(worker_caps(), tool, arguments)
    assert failed and error.get("field") == field, error


def test_string_arguments_are_named(rpc_call):
    failed, error = rpc_call(worker_caps(), "read_prerequisite_report", json.dumps({"task": "producer"}))
    assert failed and error["code"] == "INVALID_ARGUMENTS" and mentions(error, "arguments"), error


def test_fabricated_tool_name_is_explained(rpc_call):
    failed, error = rpc_call(worker_caps(), "bash", {"command": "ls"})
    assert failed and ("not authorized" in explanation(error).lower() or mentions(error, "list_code")), error


def test_repeated_schema_invalid_call_reaches_no_progress(rpc_call):
    caps = worker_caps()
    caps.task = task_state("fixture", constraints={}, criteria=["reply"])
    codes = [rpc_call(caps, "read_prerequisite_report", {"page": "zero", "task": "producer"})[1]["code"]
             for _ in range(3)]
    assert codes[2] == "NO_PROGRESS", codes


def test_schema_invalid_calls_count_toward_the_cap(rpc_call):
    caps = worker_caps()
    for page in range(64):
        assert rpc_call(caps, "read_prerequisite_report", {"page": f"p{page}", "task": "producer"})[0]
    failed, error = rpc_call(caps, "list_code", {})
    assert failed and "budget" in explanation(error).lower(), error


def test_call_cap_error_is_clear(rpc_call):
    caps = worker_caps()
    for _ in range(64):
        assert rpc_call(caps, "list_code", {}) == (False, "solution.py")
    failed, error = rpc_call(caps, "list_code", {})
    assert failed and "budget" in explanation(error).lower() and not error["retryable"], error


def test_continuation_slice_refuses_unsafe_tools_before_checking_arguments(home, rpc_call):
    """A slice names the terminal requirement, not the malformed arguments it would never run."""
    caps = Capabilities(create_tools(home, Actions(home), "replay"),
                        allowed_calls={"action_history", "action_schema", "skill_library"})
    failed, error = rpc_call(caps, "propose", {"action": 5, "extra": True})
    assert failed and error["code"] == "TERMINAL_REQUIRED" and "terminal" in error["message"]
    assert error["allowed"] == ["action_history", "action_schema", "skill_library"]
    assert caps.dispatch_counts == (1, 0)
