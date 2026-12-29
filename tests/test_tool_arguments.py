"""R38 P1.2 helpers: curated argument errors that name the field, never the raw value."""
import inspect
import json

import pytest

from amazonia.egin_bridge import Capabilities, rpc
from amazonia.storage import Blocked
from amazonia.task_runtime import finish_turn, task_state
from amazonia.tool_arguments import check_arguments, expected
from amazonia.tool_errors import ArgumentError, ToolError, closest, hint, public_error, require_id

SECRET = "sk-fixture-secret"


def rpc_call(caps, name, arguments):
    reply = rpc(caps, {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                       "params": {"name": name, "arguments": arguments}})["result"]
    payload = json.loads(reply["content"][0]["text"])
    return reply["isError"], payload["error"] if reply["isError"] else payload


@pytest.mark.parametrize("value,choices,match", [
    ("Brief", ["brief", "notes"], "brief"),                       # case-insensitive exact
    ("list_cod", ["list_code", "run_solution"], "list_code"),     # close spelling
    ("page_start", ["task", "page"], "page"),                     # shared word
    ("scope brief and query plan", ["brief", "notes"], "brief"),  # allowed value in a sentence
    ("host", ["register_host", "register_project"], "register_host"),
    ("project", ["active_project", "autonomous_project"], None),  # ambiguous: no guess
    ("zzz", ["brief"], None),
    (None, ["brief"], None),
    ("x" * 500, ["brief"], None),
])
def test_closest_only_suggests_an_allowed_choice(value, choices, match):
    assert closest(value, choices) == match


@pytest.mark.parametrize("value,choices,match", [
    ("cluster-prod", ["cluster-test", "laptop"], None),  # never a different real target
    ("prod", ["cluster-prod"], None),
    ("Cluster-Prod", ["cluster-prod", "laptop"], "cluster-prod"),
    ("cluster-prd", ["cluster-prod", "laptop"], "cluster-prod"),
    ("host-2", ["host-1"], None),
])
def test_identifier_suggestions_are_strict(value, choices, match):
    assert closest(value, choices, loose=False) == match


def test_loose_matching_is_kept_for_closed_vocabularies():
    assert closest("cluster-prod", ["cluster-test", "laptop"]) == "cluster-test"


def test_hint_is_bounded_and_never_echoes_the_value():
    details = hint(SECRET, [f"choice-{i}" for i in range(100)])
    assert len(details["allowed"]) == 64 and SECRET not in json.dumps(details)


def test_hint_matches_beyond_the_displayed_values():
    details = hint("choice-99", [f"choice-{i}" for i in range(100)])
    assert details["did_you_mean"] == "choice-99" and "choice-99" not in details["allowed"]


def test_unknown_host_never_suggests_another_host(tmp_path):
    from amazonia.home import Home
    home = Home(tmp_path / "state", tmp_path / "vault")
    try:
        home.store.put("hosts", "cluster-prod", {"host": {"id": "cluster-prod"}})
        home.store.put("hosts", "broken", {"status": "legacy"})
        assert home.host_ids() == ["cluster-prod"]
        with pytest.raises(ToolError) as caught:
            home.host("cluster-test")
        assert str(caught.value) == "Unknown host" and isinstance(caught.value, Blocked)
        assert caught.value.details["allowed"] == ["cluster-prod"] and "did_you_mean" not in caught.value.details
    finally:
        home.ssh_sessions.close()


@pytest.mark.parametrize("action,ssh", [("ssh_connect", True), ("connect_ssh", True), ("unapproved", False)])
def test_unknown_action_mentions_ssh_only_for_ssh_requests(action, ssh):
    from amazonia.action_contracts import describe_action
    with pytest.raises(ArgumentError) as caught:
        describe_action(action)
    assert ("/ssh-connect" in caught.value.details["message"]) is ssh
    assert "register_host" in caught.value.details["allowed"]


def test_argument_error_is_structured_and_keeps_its_exception_types():
    error = ArgumentError("scope", "Pick a scope.", allowed=["brief", "notes"], value="breif")
    assert isinstance(error, ValueError) and isinstance(error, Blocked) and str(error) == "Pick a scope."
    assert public_error(error) == {"code": "INVALID_ARGUMENTS", "message": "Pick a scope.", "retryable": True,
                                   "suggested_tools": [], "field": "scope", "allowed": ["brief", "notes"],
                                   "did_you_mean": "brief"}


def test_require_id_names_the_field_without_the_value():
    assert require_id("host-1", "host", "Use a host.") == "host-1"
    with pytest.raises(ArgumentError) as caught:
        require_id("../" + SECRET, "host", "Use a host.")
    assert caught.value.details["field"] == "host" and SECRET not in json.dumps(caught.value.details)


def tool(scope: str, page: int = 0, names: list[str] | None = None) -> dict:
    """Fixture."""
    return {}


SCHEMA = Capabilities([tool]).functions["tool"][2]
SIG = inspect.signature(tool)


@pytest.mark.parametrize("args,field", [
    ('{"scope": "x"}', "arguments"),
    (["scope"], "arguments"),
    ({"scope": "x", "bad key!": 1}, "arguments"),
    ({"scope": "x", "p" * 33: 1}, "arguments"),
    ({"scope": "x", "p" * 32: 1}, "p" * 32),
    ({"scope": "x", "pages": 1}, "pages"),
    ({}, "scope"),
    ({"scope": "x", "page": "1"}, "page"),
    ({"scope": "x", "names": [1]}, "names"),
])
def test_check_arguments_names_the_first_offending_field(args, field):
    with pytest.raises(ArgumentError) as caught:
        check_arguments("tool", SIG, SCHEMA, args)
    assert caught.value.details["field"] == field


def test_check_arguments_binds_valid_arguments_and_describes_types():
    assert check_arguments("tool", SIG, SCHEMA, {"scope": "x", "names": None}).arguments == {
        "scope": "x", "names": None}
    assert expected(SCHEMA["properties"]["names"]) == "a list of strings or null"
    assert expected({"type": "string", "enum": ["a"]}) == "one of the allowed values"


def test_invalid_enum_value_is_not_echoed():
    from typing import Literal

    def pick(scope: Literal["brief", "notes"]) -> str:
        """Fixture."""
        return scope

    failed, error = rpc_call(Capabilities([pick]), "pick", {"scope": SECRET})
    assert failed and error["field"] == "scope" and error["allowed"] == ["brief", "notes"]
    assert SECRET not in json.dumps(error)


def test_invalid_calls_are_observed_but_never_dispatched():
    calls = []

    def ping(value: int) -> int:
        """Fixture."""
        calls.append(value)
        return value

    caps = Capabilities([ping])
    caps.task = task_state("fixture", constraints={}, criteria=["reply"])
    assert rpc_call(caps, "ping", {"value": "one"})[1]["code"] == "INVALID_ARGUMENTS"
    assert caps.task["last_failure"]["count"] == 1 and caps.dispatch_counts == (1, 0) and calls == []
    assert rpc_call(caps, "ping", {"value": 1}) == (False, 1)
    assert "last_failure" not in caps.task


def test_unknown_tool_names_count_and_are_not_echoed():
    def ping() -> str:
        """Fixture."""
        return "pong"

    caps = Capabilities([ping])
    failed, error = rpc_call(caps, SECRET, {})
    assert failed and error["code"] == "TOOL_NOT_AUTHORIZED" and error["allowed"] == ["ping"]
    assert SECRET not in json.dumps(error) and caps.dispatch_counts == (1, 0)
    for _ in range(63):
        rpc_call(caps, "ping", {})
    failed, error = rpc_call(caps, "ping", {})
    assert failed and error["code"] == "CALL_BUDGET_EXHAUSTED" and not error["retryable"]
    with pytest.raises(ToolError, match="budget exhausted"):
        caps.invoke("ping", {})


def test_invalid_last_call_leaves_the_turn_blocked():
    def ping(value: int) -> int:
        """Fixture."""
        return value

    caps = Capabilities([ping])
    caps.task = task_state("fixture", constraints={}, criteria=["reply"])
    assert rpc_call(caps, "ping", {"value": "one"})[0]
    state = {"task": caps.task}
    finish_turn(state, {"status": "done", "events": [{"type": "done", "text": "Done."}]})
    assert state["task"]["phase"] == "blocked"
