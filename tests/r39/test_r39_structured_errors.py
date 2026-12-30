"""inspect_local argument errors reach the model as curated, field-named errors.

Before typed-error guard `local_inspection.locate` raised bare ValueError, which
`tool_errors.public_error` collapses to the generic INVALID_ARGUMENTS text, so the
model could not tell which field to fix.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from amazonia import local_inspection
from amazonia.tool_errors import public_error

GENERIC = "Check required fields, types and bounds against the tool schema."


@pytest.fixture
def project(home, tmp_path):
    root = tmp_path / "proj"
    (root / "src").mkdir(parents=True)
    (root / ".git").mkdir()
    (root / "src" / "main.py").write_bytes(b"print('hello')\n")
    home.store.put("projects", "proj", {"id": "proj", "path": str(root), "head": "0" * 40})
    return root


CASES = {
    "empty": ({}, "path", "INVALID_ARGUMENTS"),
    "relative_without_project": ({"path": "src/main.py"}, "project", "INVALID_ARGUMENTS"),
    "unregistered_project": ({"project": "nope", "path": "src/main.py"}, "project", "PERMISSION_DENIED"),
    "bad_offset": ({"project": "proj", "path": "src/main.py", "offset": -1}, "offset", "INVALID_ARGUMENTS"),
}


@pytest.mark.parametrize("name", sorted(CASES))
def test_inspect_local_errors_name_the_field(home, project, core_call, tmp_path, name):
    parameters, field, code = CASES[name]
    failed, error = core_call("propose", {"action": "inspect_local", "parameters": parameters})
    assert failed, error
    assert error["code"] == code
    assert error["field"] == field
    assert error["message"] != GENERIC and error["suggested_tools"]
    text = json.dumps(error)
    for form in {str(tmp_path), str(tmp_path).replace("\\", "/"), str(tmp_path).replace("\\", "\\\\"),
                 str(project)}:
        assert form not in text


def test_bare_value_error_still_collapses():
    """The boundary itself is unchanged: an uncurated exception stays generic."""
    error = public_error(ValueError("C:/Users/someone/secret"))
    assert error["message"] == GENERIC and "secret" not in json.dumps(error)


def test_locate_raises_only_structured_errors(home, project):
    from amazonia.tool_errors import ToolError
    for parameters, field, _ in CASES.values():
        with pytest.raises(ToolError) as caught:
            local_inspection.locate(home.store, parameters)
        assert caught.value.details["field"] == field


def test_bridge_passes_curated_errors_and_collapses_the_rest(rpc_call):
    """The former "Capability failed: <Type>" site (egin_bridge.rpc; removed in a4f8141, the shared error-handling integration) now
    returns a ToolError's own details and the generic text for anything else."""
    from amazonia.egin_bridge import Capabilities
    from amazonia.tool_errors import ArgumentError

    def curated(value: str = "") -> dict:
        """Raise a curated error."""
        raise ArgumentError("value", "value must name a registered thing.", suggested_tools=("action_schema",))

    def bare(value: str = "") -> dict:
        """Raise a bare error."""
        raise ValueError("C:/Users/someone/private")

    caps = Capabilities([curated, bare])
    failed, error = rpc_call(caps, "curated", {})
    assert failed and error["field"] == "value" and error["message"] == "value must name a registered thing."
    failed, error = rpc_call(caps, "bare", {})
    assert failed and error["message"] == GENERIC and "private" not in json.dumps(error)
    assert "Capability failed" not in json.dumps(error)


def test_preflight_keeps_the_structured_details():
    from amazonia.effects import require
    from amazonia.storage import PreconditionFailed
    from amazonia.tool_errors import ArgumentError

    def check():
        raise ArgumentError("offset", "offset must be an integer.", suggested_tools=("action_schema",))

    with pytest.raises(PreconditionFailed) as caught:
        require(check)
    assert caught.value.details["field"] == "offset"
    assert caught.value.details["suggested_tools"] == ["action_schema"]
    with pytest.raises(PreconditionFailed) as caught:
        require(lambda: (_ for _ in ()).throw(ValueError("bare")))
    assert not hasattr(caught.value, "details")


def test_policy_refusals_name_no_unfixable_field(home, project, tmp_path):
    from amazonia.tool_errors import ToolError
    with pytest.raises(ToolError) as caught:
        local_inspection._check_real(home.store, Path(home.store.root).resolve().parent,
                                     Path(home.store.root).resolve())
    assert "field" not in caught.value.details


def test_non_regular_file_is_blocked_not_retryable(home, project, monkeypatch):
    import stat as stat_module
    from amazonia.tool_errors import ToolError
    monkeypatch.setattr(stat_module, "S_ISREG", lambda mode: False)
    with pytest.raises(ToolError) as caught:
        local_inspection.inspect(home.store, {"project": "proj", "path": "src/main.py"})
    assert caught.value.details["code"] == "OPERATION_BLOCKED"
    assert caught.value.details["retryable"] is False and "field" not in caught.value.details
