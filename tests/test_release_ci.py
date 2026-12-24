"""Reject incomplete, skipped or wrong-commit release metadata."""
from copy import deepcopy
from pathlib import Path
import runpy

import pytest

module = runpy.run_path(str(Path(__file__).resolve().parents[1] / "scripts/check_release_ci.py"))
check, required = module["check"], module["REQUIRED"]
SHA = "1" * 40


@pytest.fixture
def run():
    def success(name):
        return {"name": name, "status": "completed", "conclusion": "success"}

    return {"headSha": SHA, "workflowName": "Python CI", "event": "workflow_dispatch",
            "status": "completed", "conclusion": "success",
            "jobs": [{**success(job), "steps": [success(step) for step in steps]}
                     for job, steps in required.items()]}


def test_complete_release_evidence(run):
    assert check(SHA, run)["metadata"] == "passed"


@pytest.mark.parametrize("defect", ["wrong_sha", "cached_event", "missing_job", "skipped_step", "duplicate"])
def test_reject_bad_release_evidence(run, defect):
    if defect == "wrong_sha":
        run["headSha"] = "2" * 40
    elif defect == "cached_event":
        run["event"] = "pull_request"
    elif defect == "missing_job":
        run["jobs"].pop()
    elif defect == "skipped_step":
        run["jobs"][-1]["steps"][-1]["conclusion"] = "skipped"
    else:
        run["jobs"].append(deepcopy(run["jobs"][-1]))
    with pytest.raises(ValueError):
        check(SHA, run)
