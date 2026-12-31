"""Action-name validation on the normal MCP proposal path."""

import json
import time
from dataclasses import replace
from pathlib import Path
from subprocess import run

import pytest

from amazonia.action_defs.definition import ActionDefinitionError
from amazonia.action_reads import undeclared_reads
from amazonia.action_registry import Registry, registry
from amazonia.actions import Actions
from amazonia.core_tools import create_tools
from amazonia.egin_bridge import Capabilities, rpc
from amazonia.home import Home
from amazonia.storage import canonical, digest
from amazonia.user_turn import record_user_turn


@pytest.fixture
def home(tmp_path):
    instance = Home(tmp_path / "state", tmp_path / "vault")
    yield instance
    instance.ssh_sessions.close()


def propose(home, action, parameters):
    caps = Capabilities(create_tools(home, Actions(home), "replay"))
    response = rpc(caps, {
        "jsonrpc": "2.0", "id": 1, "method": "tools/call",
        "params": {"name": "propose", "arguments": {"action": action, "parameters": parameters}},
    })["result"]
    return response["isError"], json.loads(response["content"][0]["text"])


@pytest.mark.parametrize(("parameters", "field"), [
    ({"id": "sample", "path": "/checkout"}, "id"),
    ({"project": "sample"}, "directory"),
    ({"project": "sample", "directory": "/checkout", "typo": True}, "typo"),
])
def test_bad_register_project_is_refused_before_any_effect(home, monkeypatch, parameters, field):
    def unexpected(*args):
        pytest.fail("An invalid proposal reached preparation or approval")

    original = registry()
    action = original.actions["register_project"]
    monkeypatch.setattr("amazonia.actions.registry", lambda: Registry({
        **original.actions, action.name: replace(action, prepare=unexpected),
    }))
    monkeypatch.setattr("amazonia.class_grants.auto_approve", unexpected)
    record_user_turn(home.store, "replay", "Register the project sample at /checkout")
    is_error, reply = propose(home, action.name, parameters)
    error = reply["error"]
    assert is_error
    assert error["code"] == "INVALID_ARGUMENTS" and error["retryable"]
    assert error["field"] == field and error["allowed"] == ["project", "directory"]
    assert error["expected"]["action"] == action.name
    assert not list(home.store.items("proposals"))
    assert not list(home.store.items("projects"))


@pytest.mark.parametrize("key", ["_proposal", "_resume", "guidance_snapshot", "_candidate"])
def test_code_task_refuses_model_supplied_internal_fields(home, key):
    is_error, reply = propose(home, "code_task", {
        "project": "sample", "task_id": "read", "objective": "Read the README", key: "supplied",
    })
    assert is_error
    error = reply["error"]
    assert error["code"] == "INVALID_ARGUMENTS"
    assert error["field"] == key and key not in error["allowed"]
    assert not list(home.store.items("proposals"))


def init_checkout(checkout):
    run(["git", "init", "-q", str(checkout)], check=True)
    run(["git", "-C", str(checkout), "-c", "user.name=Fixture", "-c", "user.email=test@example.org",
         "commit", "-q", "--allow-empty", "-m", "Fixture"], check=True)


def test_corrected_register_project_can_be_proposed_and_approved(home, tmp_path):
    checkout = tmp_path / "checkout"
    init_checkout(checkout)
    record_user_turn(home.store, "replay", "Register the project sample")
    parameters = {"project": "sample", "directory": str(checkout)}
    assert propose(home, "register_project", {"id": "sample", "path": str(checkout)})[0]
    is_error, result = propose(home, "register_project", parameters)
    assert not is_error and result["status"] == "pending"
    signed = {"session": "replay", "action": "register_project", "parameters": parameters}
    assert home.store.get("proposals", result["id"])["fingerprint"] == digest(signed)
    assert not home.store.get("projects", "sample")
    Actions(home).execute(result["id"], "replay", digest(signed))
    assert home.store.get("projects", "sample")["path"] == str(checkout)


def assert_declared_reads(action):
    missing = undeclared_reads(action)
    assert not missing, f"action_defs/{action.name}: {missing}. Declare these keys in params."


def test_every_action_declares_its_reads():
    for name, action in registry().actions.items():
        registry().contract(name)
        assert_declared_reads(action)


def test_read_check_replays_undeclared_register_project_key():
    action = registry().actions["register_project"]
    broken = replace(action, params=replace(action.params, required=("directory",)),
                     contract={"directory": "existing git root"})
    Registry({action.name: broken}).contract(action.name)
    with pytest.raises(AssertionError, match=r"register_project.*preflight.*project.*Declare.*params"):
        assert_declared_reads(broken)


def test_contract_check_rejects_an_undeclared_key():
    action = registry().actions["register_project"]
    broken = replace(action, params=replace(action.params, required=("directory",)))
    with pytest.raises(ActionDefinitionError, match=r"register_project.*project.*params.required"):
        Registry({action.name: broken}).contract(action.name)


def baseline_payloads(checkout):
    """Signed bodies captured by running the same requests against the reference revision."""
    fixtures = Path(__file__).with_name("fixtures") / "signed_proposals.json"
    escaped = json.dumps(str(checkout))[1:-1]
    return json.loads(fixtures.read_text(encoding="utf-8").replace("<checkout>", escaped))


def test_signed_payloads_match_base(home, tmp_path, monkeypatch):
    from r41.proposal_cases import proposal_cases

    baseline = baseline_payloads(tmp_path)
    actions = Actions(home)
    cases = proposal_cases(home, tmp_path, monkeypatch)
    assert {name for name, _, _ in cases} == set(registry().names)
    assert {f"{name}/{variant}" for name, variant, _ in cases} <= set(baseline)
    for name, variant, request in cases:
        if name == "code_task":
            # Retiring dynamic guidance changes this one approved snapshot. Keep every other
            # signed field stable and verify the new body is fingerprinted exactly.
            key = f"{name}/{variant}"
            signed = baseline[key]
            proposal = actions.propose(name, request, signed["session"])
            current = {field: proposal[field] for field in signed}
            expected = dict(signed)
            expected["parameters"] = {**signed["parameters"],
                                      "guidance_snapshot": proposal["parameters"]["guidance_snapshot"]}
            assert canonical(current) == canonical(expected), key
            assert proposal["fingerprint"] == digest(current), key
            continue
        key = f"{name}/{variant}"
        signed = baseline[key]
        proposal = actions.propose(name, request, signed["session"])
        assert canonical({field: proposal[field] for field in signed}) == canonical(signed), key
        assert proposal["fingerprint"] == digest(signed), key


def test_base_pending_record_is_still_approvable(home, tmp_path):
    init_checkout(tmp_path)
    signed = baseline_payloads(tmp_path)["register_project/standard"]
    fingerprint = digest(signed)
    home.store.put("proposals", "p-base", {
        **signed, "id": "p-base", "fingerprint": fingerprint,
        "status": "pending", "created_at": time.time(),
    })
    Actions(home).execute("p-base", signed["session"], fingerprint)
    assert home.store.get("proposals", "p-base")["status"] == "completed"
    assert home.store.get("projects", signed["parameters"]["project"])["path"] == str(tmp_path)
