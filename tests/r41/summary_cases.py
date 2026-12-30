"""The approval text of every action, captured before the text moved into the action folders.

`records()` starts from every entry of fixtures/signed_proposals.json and adds hand-written
variants so that each branch of the approval text runs. `render()` is what the owner sees:
the full and the brief text, or the error the text raised. Run as a script, with
PYTHONPATH=src:tests, it writes fixtures/action_summaries.json. That fixture is written once,
on the source before the move, and is never regenerated afterwards.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

from amazonia.presentation import describe

FIXTURES = Path(__file__).with_name("fixtures")
SIGNED = FIXTURES / "signed_proposals.json"
OUTPUT = FIXTURES / "action_summaries.json"


def _record(action: str, parameters: dict) -> dict:
    return {"id": "p-example", "fingerprint": "f" * 64, "action": action, "parameters": parameters}


def _variant(signed: dict, key: str, edit=None, *, record=None) -> dict:
    """A copy of a signed case; `edit` changes the parameters and `record` adds record fields."""
    parameters = copy.deepcopy(signed[key]["parameters"])
    if edit is not None:
        edit(parameters)
    result = _record(signed[key]["action"], parameters)
    result.update(record or {})
    return result


def records() -> dict[str, dict]:
    signed = json.loads(SIGNED.read_text(encoding="utf-8"))
    cases = {key: _record(value["action"], value["parameters"]) for key, value in signed.items()}

    def code(parameters):
        parameters.update(write=True, preflight_tests=[["pytest", "-q"]], max_preflight_repairs=0)

    def code_repairs(parameters):
        code(parameters)
        parameters["max_preflight_repairs"] = 1

    def reproduction(parameters):
        parameters["reproduction_test"] = {"test": "tests/test_case.py::test_case", "exit_code": 1}

    def reproduction_signature(parameters):
        parameters["reproduction_test"] = {"test": "tests/test_case.py::test_case", "exit_code": 1,
                                           "failure_contains": ["AssertionError"]}

    cases["variant/code-task-tests-note"] = _variant(signed, "code_task/standard",
                                                     record={"tests_note": "Tests run in the sandbox."})
    cases["variant/code-task-regression-and-checks"] = _variant(
        signed, "code_task/standard",
        lambda p: p.update(regression_paths=["tests/r99/test_new.py"],
                           output_checks=[{"path": "out.txt", "contains": "ok"}]))
    cases["variant/code-task-reproduction"] = _variant(signed, "code_task/standard", reproduction)
    cases["variant/code-task-reproduction-signature"] = _variant(signed, "code_task/standard", reproduction_signature)
    cases["variant/code-task-write-repairs-0"] = _variant(signed, "code_task/standard", code)
    cases["variant/code-task-write-repairs-1"] = _variant(signed, "code_task/standard", code_repairs)
    cases["variant/code-task-exploration"] = _variant(
        signed, "code_task/standard", lambda p: p.update(exploration_seconds=60, objective="g" * 400))

    def acceptance(parameters):
        parameters.update(acceptance={"command": ["pytest", "-q"]}, max_worker_seconds=100)

    cases["variant/investigate-code-acceptance"] = _variant(signed, "investigate_code/standard", acceptance)
    cases["variant/investigate-dossier-no-abstracts"] = _variant(
        signed, "investigate_dossier/standard", lambda p: p.update(include_abstracts=False))

    def code_step(parameters):
        step = parameters["contract"]["steps"][0]
        step.update(kind="code", agent_objective="c" * 300, argv=[], max_memory_mb=512, max_minutes=30,
                    preflight_tests=[["pytest", "-q"]],
                    preflight_resources={"cpus": 1, "memory_mb": 100, "minutes": 5},
                    software_environment="amazonia-env",
                    software_recovery=[{"action": "retry", "when": "missing"}])
        parameters["contract"]["input_artifacts"] = ["input-1"]

    def long_command(parameters):
        parameters["contract"]["steps"][0]["argv"] = ["python3", "-c", "x" * 300]
        parameters["contract"]["steps"][0]["max_memory_mb"] = 256

    cases["variant/submit-campaign-code-step"] = _variant(signed, "submit_campaign/standard", code_step)
    cases["variant/submit-campaign-code-step-with-qc"] = _variant(
        signed, "submit_campaign/with-qc", code_step)
    cases["variant/submit-campaign-long-command"] = _variant(signed, "submit_campaign/standard", long_command)

    def conda_recipe(parameters):
        parameters.update(recipe={"backend": "conda", "packages": ["samtools=1.20"],
                                  "tests": [["samtools", "--version"]], "timeout": 600})

    def container_recipe(parameters):
        parameters.update(recipe={"backend": "container", "image": "registry.example/tools:1",
                                  "tests": [["tool", "--version"]], "timeout": 900})

    cases["variant/install-software-conda"] = _variant(signed, "install_software/standard", conda_recipe)
    cases["variant/install-software-container"] = _variant(signed, "install_software/standard", container_recipe)

    def retire(parameters):
        parameters.update(operation="retire")

    def scoped_record(parameters):
        parameters.update(project="repo-1", expected_revision="r-1")

    cases["variant/learn-instinct-retire"] = _variant(signed, "learn_instinct/standard", retire)
    cases["variant/learn-instinct-project-record"] = _variant(signed, "learn_instinct/standard", scoped_record)

    cases["variant/set-evolution-enabled-true"] = _variant(
        signed, "set_evolution_enabled/standard", lambda p: p.update(enabled=True))
    cases["variant/authorize-entire-review-enabled"] = _variant(
        signed, "authorize_entire_review/standard", lambda p: p.update(enabled=True))

    def input_resources(parameters):
        parameters.update(resources={"cpus": 1, "memory_mb": 100, "minutes": 5})

    def input_with_checksum(parameters):
        input_resources(parameters)
        parameters.update(expected_sha256="a" * 64)

    cases["variant/register-input-no-checksum"] = _variant(signed, "register_input/standard", input_resources)
    cases["variant/register-input-with-checksum"] = _variant(signed, "register_input/standard", input_with_checksum)

    def long_value(parameters):
        parameters["note"] = "n" * 300

    cases["variant/generic-value-over-200"] = _variant(signed, "register_project/standard", long_value)
    cases["variant/retired-action"] = _record("retired_action", {"name": "old", "count": 2})
    return cases


def render(record: dict) -> dict:
    """The owner's text for one record: the full and the brief form, or the error it raised."""
    try:
        return {"full": describe(record), "brief": describe(record, brief=True)}
    except Exception as exc:  # the error itself is the pinned behaviour
        return {"error": f"{type(exc).__name__}: {exc}"}


def capture() -> dict:
    return {key: render(record) for key, record in sorted(records().items())}


if __name__ == "__main__":
    OUTPUT.write_text(json.dumps(capture(), sort_keys=True, indent=1, ensure_ascii=False) + "\n",
                      encoding="utf-8")
    print(f"wrote {OUTPUT}")
