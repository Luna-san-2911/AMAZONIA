"""Check normalized scheduler accounting without any site access."""
from pathlib import Path
import runpy

import pytest

check = runpy.run_path(str(Path(__file__).resolve().parents[1] /
                         "scripts/check_site_accounting.py"))["reconcile"]


def test_terminal_and_definitively_absent():
    terminal = {"intent": "a", "status": "terminal", "job": "cluster:42"}
    report = check({"expected_intents": ["a", "b"], "observations": [
        terminal, terminal, {"intent": "b", "status": "absent", "job": None},
    ]})
    assert report["accounting_reconciled"]
    assert report["intents"]["a"] == {"outcome": "terminal", "jobs": ["cluster:42"]}


@pytest.mark.parametrize("observations,reason", [
    ([], "unresolved"),
    ([("a", "uncertain", None)], "unresolved"),
    ([("a", "active", "cluster:42")], "unresolved"),
    ([("a", "terminal", "cluster:42"), ("a", "terminal", "cluster:43")],
     "conflicting_job_mapping"),
    ([("a", "terminal", "cluster:42"), ("b", "terminal", "cluster:42")],
     "conflicting_job_mapping"),
    ([("a", "terminal", "cluster:42"), ("a", "absent", None)], "conflicting_accounting"),
])
def test_missing_uncertain_or_conflicting_accounting_blocks(observations, reason):
    report = check({"expected_intents": ["a", "b"], "observations": [
        {"intent": intent, "status": status, "job": job} for intent, status, job in observations
    ]})
    assert not report["accounting_reconciled"]
    assert report["intents"]["a"]["outcome"] == reason
