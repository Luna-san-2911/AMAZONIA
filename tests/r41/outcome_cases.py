"""Proposal and result pairs that pin how each action's outcome is assessed.

Every action with its own evidence rules has a verified case, a failed or unverified case and a
malformed case; the rest share the default outcome, which is covered by an unknown action and by
`remember`. `python tests/r41/outcome_cases.py` (with PYTHONPATH=src:tests) writes the fixture.
"""
from __future__ import annotations

import json
from pathlib import Path

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "action_outcomes.json"
FINGERPRINT = "f" * 64
DIGEST = "d" * 64


def _proposal(action: str, parameters: dict) -> dict:
    return {"id": "p-example", "fingerprint": FINGERPRINT, "action": action, "parameters": parameters}


def _passing_tests(argv_lists: list, stdout: str = "3 passed") -> list:
    return [{"argv": argv, "passed": True, "exit_code": 0, "stdout": stdout, "stderr": "",
             "stdout_sha256": DIGEST} for argv in argv_lists]


def records() -> dict:
    """{key: (proposal, result)} for every case; keys are sorted by the fixture writer."""
    hashes = {"index.html": "a" * 64}
    viewports = [{"width": 1280, "passed": True, "sha256": "b" * 64},
                 {"width": 390, "passed": True, "sha256": "c" * 64}]
    browser = {"hashes": hashes, "viewports": viewports, "passed": True}
    code_params = {"objective": "Add the greeting", "preflight_tests": [["pytest", "-q"]]}
    code_pre = {"passed": True, "worktree_unchanged_during_tests": True, "checks": _passing_tests([["pytest", "-q"]])}
    browser_line = 'AMAZONIA_BROWSER {"rendered": true, "interaction_passed": true, "functional_passed": true}'
    software_recipe = {"tests": [["Rscript", "-e", "packageVersion('stats')"],
                                 ["Rscript", "-e", "stopifnot(TRUE)"]]}
    software_tests = [{"argv": argv, "exit_code": 0, "stdout_sha256": DIGEST} for argv in software_recipe["tests"]]
    cases = {
        "browser_check/verified": (_proposal("browser_check", {"hashes": hashes}), browser),
        "browser_check/failed": (_proposal("browser_check", {"hashes": hashes}), {**browser, "passed": False}),
        "browser_check/malformed": (_proposal("browser_check", {"hashes": hashes}), {}),
        "investigate_code/verified": (
            _proposal("investigate_code", {"acceptance": "tests pass"}),
            {"status": "completed", "synthesis": {"review": "reviewed", "selected_worktree": "wt-1"}}),
        "investigate_code/unverified": (
            _proposal("investigate_code", {"acceptance": "tests pass"}),
            {"status": "partial", "synthesis": {"review": "incomplete_or_stale"}}),
        "investigate_code/malformed": (_proposal("investigate_code", {"acceptance": "tests pass"}), {}),
        "investigate_code/no_acceptance": (
            _proposal("investigate_code", {"tasks": []}), {"status": "completed"}),
        "evaluate_learning_update/verified": (
            _proposal("evaluate_learning_update", {}),
            {"regressions": 0, "held_out_gains": ["task-1"], "passed": True}),
        "evaluate_learning_update/unverified": (
            _proposal("evaluate_learning_update", {}),
            {"regressions": 1, "held_out_gains": ["task-1"], "passed": True}),
        "evaluate_learning_update/malformed": (_proposal("evaluate_learning_update", {}), {}),
        "code_task/verified": (
            _proposal("code_task", code_params), {"preflight": code_pre}),
        "code_task/bug_repair": (
            _proposal("code_task", {**code_params, "objective": "Fix the parser bug",
                                    "reproduction_test": ["pytest", "-k", "parser"]}),
            {"preflight": code_pre, "reproduction": {"reproduced": True}}),
        "code_task/web": (
            _proposal("code_task", {**code_params, "objective": "Check the web app page"}),
            {"preflight": {**code_pre, "checks": _passing_tests([["pytest", "-q"]], browser_line)}}),
        "code_task/file": (
            _proposal("code_task", {**code_params, "output_checks": [{"path": "out.csv"}]}),
            {"preflight": {**code_pre, "artifacts": [{"passed": True}]}}),
        "code_task/failed": (
            _proposal("code_task", code_params),
            {"preflight": {"passed": False, "infrastructure_failure": True, "checks": []}}),
        "code_task/malformed": (_proposal("code_task", code_params), None),
        "test_worktree/verified": (
            _proposal("test_worktree", {"key": "wt-1", "argv": ["pytest"], "timeout": 30}),
            {"exit_code": 0, "passed": True, "worktree_unchanged_during_tests": True}),
        "test_worktree/failed": (
            _proposal("test_worktree", {"key": "wt-1", "argv": ["pytest"], "timeout": 30}),
            {"exit_code": 1, "passed": False, "worktree_unchanged_during_tests": True}),
        "test_worktree/malformed": (
            _proposal("test_worktree", {"key": "wt-1", "argv": ["pytest"], "timeout": 30}), {}),
        "install_software/verified": (
            _proposal("install_software", {"recipe": software_recipe}),
            {"resolved_fingerprint": "e" * 64, "recipe": software_recipe, "tests": software_tests}),
        "install_software/unverified": (
            _proposal("install_software", {"recipe": software_recipe}),
            {"resolved_fingerprint": "e" * 64, "recipe": software_recipe, "tests": []}),
        "install_software/malformed": (_proposal("install_software", {"recipe": software_recipe}), {}),
        "accept_campaign/verified": (
            _proposal("accept_campaign", {"host": "h", "id": "c-1", "fingerprint": FINGERPRINT,
                                          "evidence": "e"}),
            {"fingerprint": FINGERPRINT, "artifacts": ["x.csv"], "qc_receipt_sha256": DIGEST}),
        "accept_campaign/unverified": (
            _proposal("accept_campaign", {"host": "h", "id": "c-1", "fingerprint": FINGERPRINT,
                                          "evidence": "e"}),
            {"fingerprint": "0" * 64, "artifacts": ["x.csv"], "qc_receipt_sha256": DIGEST}),
        "accept_campaign/malformed": (
            _proposal("accept_campaign", {"host": "h", "id": "c-1", "fingerprint": FINGERPRINT,
                                          "evidence": "e"}), {}),
        "submit_campaign/receipt": (
            _proposal("submit_campaign", {"host": "h", "id": "c-1"}), {"job_id": "123"}),
        "submit_campaign/malformed": (_proposal("submit_campaign", {"host": "h", "id": "c-1"}), {}),
        "submit_scientific_qc/receipt": (
            _proposal("submit_scientific_qc", {"host": "h", "id": "c-1", "plan": {}}), {"job_id": "124"}),
        "submit_scientific_qc/malformed": (
            _proposal("submit_scientific_qc", {"host": "h", "id": "c-1", "plan": {}}), None),
        "resume_campaign/receipt": (_proposal("resume_campaign", {"host": "h", "id": "c-1"}), {"job_id": "125"}),
        "resume_campaign/malformed": (_proposal("resume_campaign", {"host": "h", "id": "c-1"}), {}),
        "register_input/receipt": (
            _proposal("register_input", {"host": "h", "key": "k", "path": "p", "resources": {}}),
            {"job_id": "126"}),
        "register_input/malformed": (
            _proposal("register_input", {"host": "h", "key": "k", "path": "p", "resources": {}}), {}),
        "register_project/verified": (
            _proposal("register_project", {"project": "repo-1", "directory": "/data/repo"}),
            {"id": "repo-1", "head": "a" * 40}),
        "register_project/unverified": (
            _proposal("register_project", {"project": "repo-1", "directory": "/data/repo"}),
            {"id": "other", "head": "a" * 40}),
        "register_project/malformed": (
            _proposal("register_project", {"project": "repo-1", "directory": "/data/repo"}), {}),
        "register_remote_project/verified": (
            _proposal("register_remote_project", {"host": "h", "project": "repo-1", "directory": "/srv/repo"}),
            {"id": "repo-1", "head": "a" * 40}),
        "register_remote_project/malformed": (
            _proposal("register_remote_project", {"host": "h", "project": "repo-1", "directory": "/srv/repo"}),
            {}),
        "publish_worktree/verified": (
            _proposal("publish_worktree", {"key": "wt-1", "title": "t", "body": "b", "expected_diff": DIGEST}),
            {"commit": "a" * 40, "pull_request": "https://example.invalid/pr/1", "draft": True}),
        "publish_worktree/unverified": (
            _proposal("publish_worktree", {"key": "wt-1", "title": "t", "body": "b", "expected_diff": DIGEST}),
            {"commit": "a" * 40, "pull_request": "https://example.invalid/pr/1", "draft": False}),
        "publish_worktree/malformed": (
            _proposal("publish_worktree", {"key": "wt-1", "title": "t", "body": "b", "expected_diff": DIGEST}),
            {}),
        "remember/default": (_proposal("remember", {"note": "text"}), {"stored": True}),
        "no_such_action/default": (_proposal("no_such_action", {}), {"anything": 1}),
    }
    return cases


def _without_times(value):
    if isinstance(value, dict):
        return {key: _without_times(item) for key, item in value.items() if key != "observed_at"}
    if isinstance(value, list):
        return [_without_times(item) for item in value]
    return value


def fixture_text() -> str:
    """The fixture: assess() output for every case, observed_at removed, byte-stable."""
    from amazonia.outcomes import assess

    seen = {key: _without_times(assess(proposal, result)) for key, (proposal, result) in records().items()}
    return json.dumps(seen, indent=1, sort_keys=True) + "\n"


if __name__ == "__main__":
    FIXTURE.write_text(fixture_text(), encoding="utf-8")
    print(f"wrote {FIXTURE}")
