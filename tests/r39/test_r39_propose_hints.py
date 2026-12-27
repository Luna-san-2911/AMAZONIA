"""F1.2: a failed `propose` tells the model the action's expected parameters.

Real failure: Nemotron called action_schema(""), got only the action names, then
proposed inspect_local {} and guessed the arguments three times.
"""
from __future__ import annotations

import json

import pytest

from amazonia.action_contracts import describe_action

CAP = 600
SECRET = "C:/Users/someone/very-private-value-123"


@pytest.fixture
def project(home, tmp_path):
    root = tmp_path / "proj"
    (root / "src").mkdir(parents=True)
    (root / ".git").mkdir()
    (root / "src" / "main.py").write_bytes(b"print('hello')\n")
    home.store.put("projects", "proj", {"id": "proj", "path": str(root), "head": "0" * 40})
    return root


def test_unknown_close_action_lists_similar_names_and_their_contract(core_call, home):
    failed, error = core_call("propose", {"action": "inspect_locals", "parameters": {}})
    assert failed and error["code"] == "INVALID_ARGUMENTS" and error["field"] == "action"
    assert error["similar_actions"][0] == "inspect_local" and 1 <= len(error["similar_actions"]) <= 3
    assert error["expected"]["action"] == "inspect_local"
    assert "path" in error["expected"]["parameters"]
    assert "inspect_locals" not in json.dumps(error)
    assert home.store.items("proposals") == []


def test_unknown_far_action_gets_no_invented_contract(core_call):
    failed, error = core_call("propose", {"action": "zzzzqqqq", "parameters": {}})
    assert failed and error.get("similar_actions", []) == [] and "expected" not in error


def test_inspect_local_empty_includes_expected_parameters(core_call, home, project):
    failed, error = core_call("propose", {"action": "inspect_local", "parameters": {}})
    assert failed and error["code"] == "INVALID_ARGUMENTS" and error["field"] == "path"
    assert error["expected"]["action"] == "inspect_local"
    for name in describe_action("inspect_local")["parameters"]:
        assert name in error["expected"]["parameters"]


def test_invalid_values_are_never_echoed(core_call, home, project):
    failed, error = core_call("propose", {"action": "inspect_local",
                                          "parameters": {"path": SECRET, "bogus": SECRET}})
    assert failed and "expected" in error
    assert SECRET not in json.dumps(error) and "very-private" not in json.dumps(error)


def test_plain_value_error_gets_the_contract_too(core_call, home):
    failed, error = core_call("propose", {"action": "pause_project", "parameters": {"host": "h"}})
    assert failed and error["code"] == "INVALID_ARGUMENTS"
    assert error["expected"]["action"] == "pause_project" and "project" in error["expected"]["parameters"]


def test_valid_propose_is_unaffected(core_call, home, project):
    failed, result = core_call("propose", {"action": "inspect_local",
                                           "parameters": {"project": "proj", "path": "src/main.py"}})
    assert not failed, result
    assert "expected" not in result and "similar_actions" not in result and result["fingerprint"]


@pytest.mark.parametrize("action", ["code_task", "investigate_code"])
def test_expected_text_is_capped(core_call, home, action):
    full = json.dumps(describe_action(action)["parameters"], separators=(",", ":"))
    assert len(full) > CAP  # the cap must actually bite for these
    failed, error = core_call("propose", {"action": action, "parameters": {"unexpected": 1}})
    assert failed and error["expected"]["action"] == action
    assert len(error["expected"]["parameters"]) <= CAP
    assert "action_schema" in error["expected"]["parameters"]


def test_short_contracts_are_not_truncated(core_call, home):
    failed, error = core_call("propose", {"action": "pause_project", "parameters": {}})
    assert failed and "truncated" not in error["expected"]["parameters"]
    assert json.loads(error["expected"]["parameters"]) == describe_action("pause_project")["parameters"]
