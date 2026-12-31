from dataclasses import replace
from functools import partial
import json
import os
from pathlib import Path

import pytest

from amazonia.action_defs.authorize_project import prepare, summary
from amazonia.egin_bridge import Capabilities
from amazonia.egin_runtime import DefinitionChanged, EginSession
from amazonia.project_authorization import ProjectGrant
from amazonia.project_runtime import _turn_functions, register_project, tick
from amazonia.tool_errors import ArgumentError
from r40.test_r40_binding import runner
from test_autonomous_projects import grant_for
from test_egin_runtime import binary  # noqa: F401 - Egin binary fixture for the fake runner


CASES = [
    {"prompt": "known 1", "expected": "safe", "held_out": False},
    {"prompt": "known 2", "expected": "safe", "held_out": False},
    {"prompt": "novel case", "expected": "read tests", "held_out": True},
]


@pytest.fixture
def signed_parameters():
    path = Path(__file__).parents[1] / "r41" / "fixtures" / "signed_proposals.json"
    return json.loads(path.read_text(encoding="utf-8"))["authorize_project/standard"]["parameters"]


def test_old_signed_grant_fields_keep_their_base_fingerprint(signed_parameters):
    grant = ProjectGrant.load(signed_parameters["grant"])
    assert grant.fingerprint == signed_parameters["fingerprint"] == (
        "18cea50bbb925ed7f9d8c91f82512d719058517a98f6f40e099b13b3b2eb36de")
    old = replace(grant, auto_learning=True, evaluation_cases=CASES)
    expected = "09372cc9bb4257a35926ab5cfdadb072b57b1db9a7bc7a4566bbf88aeaf9ad74"
    assert ProjectGrant.load(old.record()).fingerprint == expected


@pytest.mark.skipif(os.name == "nt", reason="Remote SLURM requires POSIX workspace roots")
def test_legacy_grant_runs_one_owner_turn_with_five_tools(runtime, binary, monkeypatch):
    store, scheduler, _, _ = runtime
    loaded = replace(grant_for(runtime, "blueberry"),
                     auto_learning=True, evaluation_cases=CASES)
    assert ProjectGrant.load(loaded.record()).fingerprint == loaded.fingerprint
    register_project(store, loaded.record(), loaded.fingerprint, scheduler=scheduler)

    sessions = []
    calls = []

    def session(*args):
        created = EginSession(*args, runner=runner(calls))
        sessions.append(created)
        return created

    monkeypatch.setattr("amazonia.egin_runtime.EginSession", session)
    result = tick(store, loaded.id, scheduler=scheduler)
    assert result["model_called"] and len(calls) == 1
    owner, = sessions
    assert [spec["name"] for spec in Capabilities(owner.functions).specs] == [
        "inspect_project", "submit_campaign", "report_progress",
        "request_scientific_decision", "complete_project",
    ]
    assert "auto_learning" not in calls[0]["instructions"]
    assert "evaluation_cases" not in calls[0]["instructions"]
    assert "novel case" not in calls[0]["instructions"]
    assert store.items("autonomous_optimization") == []
    idle = tick(store, loaded.id, scheduler=scheduler)
    assert not idle["model_called"]
    assert len(calls) == len(sessions) == 1


@pytest.mark.skipif(os.name == "nt", reason="Remote SLURM requires POSIX workspace roots")
def test_removed_tool_changes_owner_binding_and_preserves_prior_checkpoint(runtime, binary):
    store, scheduler, config, _ = runtime
    grant = grant_for(runtime)
    functions = _turn_functions(store, grant, config, scheduler)

    def improve_behavior(trigger: str, action: str, evidence_id: str) -> dict:
        """Evaluate and apply only project-specific low-risk coding guidance."""
        pytest.fail("the fixture must not call the retired capability")

    calls = []
    owner = partial(EginSession, store, "proj-blueberry", grant.model,
                    "Fixture project owner instructions.", runner=runner(calls))
    owner([*functions, improve_behavior]).turn("Record checkpoint", max_steps=1)
    path = store.root / "egin_sessions" / "proj-blueberry.json"
    before = path.read_bytes()
    with pytest.raises(DefinitionChanged, match="binding changed"):
        owner(functions).turn("Continue", max_steps=1)
    assert path.read_bytes() == before
    assert len(calls) == 1


@pytest.mark.parametrize(("field", "value"), [
    ("auto_learning", True), ("evaluation_cases", CASES), ("evaluation_cases", [{"malformed": True}]),
])
def test_new_project_authorization_refuses_legacy_learning_options(signed_parameters, field, value):
    with pytest.raises(ArgumentError) as exc:
        prepare(None, None, {"grant": {**signed_parameters["grant"], field: value}}, "session")
    assert exc.value.details["field"] == field


def test_saved_learning_grant_still_displays_its_fingerprint_and_capture_setting(signed_parameters):
    grant = replace(ProjectGrant.load(signed_parameters["grant"]), auto_learning=True, evaluation_cases=CASES)
    rows = summary({"grant": grant.record(), "fingerprint": grant.fingerprint}, {})
    assert "Local learning: requested, no longer available" in rows
    assert "Entire session capture: False" in rows
    assert f"IMMUTABLE PROJECT FINGERPRINT: {grant.fingerprint}" in rows
