"""Project memory rules, read from the action folders.

The expected values are literal: a folder that moves its scope, event or proof changes
these tests, not the expectations.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from amazonia.home import Home
from amazonia.project_memory import action_scope, track_action, track_failure
from amazonia.storage import Blocked, Store, digest

PROJECT = "coffee"


def _store_rows(store: Store) -> None:
    store.put("delegations", "run1", {"contract": {"project": PROJECT, "id": "run1"}})
    store.put("worktrees", "wk1", {"project": PROJECT})


SCOPE_TABLE = [
    ("browser_check", {"project": PROJECT}, ("coffee", "browser_check:coffee")),
    ("visual_review", {"project": PROJECT}, ("coffee", "visual_review:coffee")),
    ("investigate_code", {"project": PROJECT, "batch_id": "b1"}, ("coffee", "investigation:b1")),
    ("investigate_dossier", {"project": PROJECT, "batch_id": "b1"}, ("coffee", "investigation:b1")),
    ("register_project", {"project": PROJECT}, ("coffee", "project:coffee")),
    ("register_remote_project", {"project": PROJECT}, ("coffee", "register_remote_project:coffee")),
    ("remember", {"project": PROJECT}, ("coffee", "remember:coffee")),
    ("research_dossier", {"project": PROJECT}, ("coffee", "research_dossier:coffee")),
    ("record_method", {"project": PROJECT}, ("coffee", "record_method:coffee")),
    ("code_task", {"project": PROJECT, "task_id": "t1"}, ("coffee", "code:t1")),
    ("submit_campaign", {"contract": {"project": PROJECT, "id": "c1"}}, ("coffee", "campaign:c1")),
    ("resume_campaign", {"id": "run1"}, ("coffee", "campaign:run1")),
    ("pause_campaign", {"id": "run1"}, ("coffee", "campaign:run1")),
    ("accept_campaign", {"id": "run1"}, ("coffee", "campaign:run1")),
    ("submit_scientific_qc", {"id": "run1"}, ("coffee", "campaign:run1")),
    ("test_worktree", {"key": "wk1"}, ("coffee", "worktree:wk1")),
    ("preview_worktree", {"key": "wk1"}, ("coffee", "worktree:wk1")),
    ("publish_worktree", {"key": "wk1"}, ("coffee", "worktree:wk1")),
]


@pytest.mark.parametrize("action, params, expected", SCOPE_TABLE, ids=[row[0] for row in SCOPE_TABLE])
def test_scope_of_each_tracked_action(tmp_path, action, params, expected):
    store = Store(tmp_path / "store")
    _store_rows(store)
    assert action_scope(store, action, params) == expected


def test_actions_without_a_scope_return_none(tmp_path):
    store = Store(tmp_path / "store")
    _store_rows(store)
    assert action_scope(store, "answer_project", {"project": PROJECT, "host": "h"}) is None
    assert action_scope(store, "inspect_local", {"path": "/x", "project": PROJECT}) is None
    assert action_scope(store, "no_such_action", {"project": PROJECT}) is None


def test_campaign_and_worktree_scopes_need_their_store_row(tmp_path):
    store = Store(tmp_path / "store")
    assert action_scope(store, "resume_campaign", {"id": "missing"}) is None
    assert action_scope(store, "test_worktree", {"key": "missing"}) is None


def _home(tmp_path):
    return Home(tmp_path / "state", tmp_path / "vault")


def _receipt(home, rid: str, action: str, params: dict, result, **extra) -> dict:
    record = {"id": rid, "action": action, "parameters": params, "status": "completed",
              "result": result, **extra}
    home.store.put("proposals", rid, record)
    return record


def _last_event(home) -> dict:
    return home.store.get("project_memory", PROJECT)["recent"][-1]


def test_test_worktree_proof_success_failure_and_unconfirmed(tmp_path):
    home = _home(tmp_path)
    _store_rows(home.store)
    track_action(home, _receipt(home, "p1", "test_worktree", {"key": "wk1"},
                                {"passed": True, "evidence": "run-1"}))
    event = _last_event(home)
    assert (event["kind"], event["outcome"], event["independently_verified"], event["evidence"]) == (
        "test", "verified", True, "test:wk1")
    assert event["scope"] == "worktree:wk1"

    track_action(home, _receipt(home, "p2", "test_worktree", {"key": "wk1"},
                                {"passed": False, "evidence": "run-2"}))
    event = _last_event(home)
    assert (event["outcome"], event["independently_verified"], event["evidence"]) == ("failed", False, "")

    track_action(home, _receipt(home, "p3", "test_worktree", {"key": "wk1"}, {"passed": True}))
    event = _last_event(home)
    assert (event["outcome"], event["independently_verified"]) == ("unconfirmed", False)

    track_action(home, _receipt(home, "p4", "test_worktree", {"key": "wk1"}, None))
    event = _last_event(home)
    assert (event["kind"], event["outcome"], event["independently_verified"]) == ("test", "completed", False)


def test_test_worktree_verification_withdrawn_by_recheck_is_unconfirmed(tmp_path):
    home = _home(tmp_path)
    _store_rows(home.store)
    track_action(home, _receipt(home, "p1", "test_worktree", {"key": "wk1"},
                                {"passed": True, "evidence": "run-1"},
                                verification={"status": "stale"}))
    event = _last_event(home)
    assert (event["outcome"], event["independently_verified"], event["evidence"]) == ("unconfirmed", False, "")


def test_code_task_proof_verified_by_passing_preflight(tmp_path):
    home = _home(tmp_path)
    _store_rows(home.store)
    track_action(home, _receipt(home, "p1", "code_task", {"project": PROJECT, "task_id": "t1"},
                                {"preflight": {"passed": True, "evidence": "pf-1"}}))
    event = _last_event(home)
    assert (event["kind"], event["outcome"], event["independently_verified"], event["evidence"]) == (
        "code", "verified", True, "preflight:t1")
    assert event["scope"] == "code:t1"


def test_code_task_without_passing_preflight_is_completed_unverified(tmp_path):
    home = _home(tmp_path)
    track_action(home, _receipt(home, "p1", "code_task", {"project": PROJECT, "task_id": "t1"},
                                {"preflight": {"passed": False, "evidence": "pf-1"}}))
    event = _last_event(home)
    assert (event["kind"], event["outcome"], event["independently_verified"]) == ("code", "completed", False)
    track_action(home, _receipt(home, "p2", "code_task", {"project": PROJECT, "task_id": "t2"}, "text"))
    assert _last_event(home)["outcome"] == "completed"


def test_code_task_verification_withdrawn_by_recheck_is_unconfirmed(tmp_path):
    home = _home(tmp_path)
    track_action(home, _receipt(home, "p1", "code_task", {"project": PROJECT, "task_id": "t1"},
                                {"preflight": {"passed": True, "evidence": "pf-1"}},
                                verification={"status": "stale"}))
    event = _last_event(home)
    assert (event["outcome"], event["independently_verified"], event["evidence"]) == ("unconfirmed", False, "")


def test_accept_campaign_proof_accepted_observed_and_withdrawn(tmp_path):
    home = _home(tmp_path)
    _store_rows(home.store)
    track_action(home, _receipt(home, "p1", "accept_campaign", {"id": "run1"},
                                {"qc_receipt_sha256": "abc"}))
    event = _last_event(home)
    assert (event["kind"], event["outcome"], event["independently_verified"], event["evidence"]) == (
        "campaign", "accepted", True, "qc:run1")

    track_action(home, _receipt(home, "p2", "accept_campaign", {"id": "run1"}, {}))
    event = _last_event(home)
    assert (event["outcome"], event["independently_verified"], event["evidence"]) == ("observed", False, "")

    track_action(home, _receipt(home, "p3", "accept_campaign", {"id": "run1"},
                                {"qc_receipt_sha256": "abc"}, verification={"status": "stale"}))
    event = _last_event(home)
    assert (event["outcome"], event["independently_verified"], event["evidence"]) == ("unconfirmed", False, "")


def test_failure_of_a_tracked_action_is_recorded_with_its_kind(tmp_path):
    home = _home(tmp_path)
    _store_rows(home.store)
    failed = {"id": "f1", "action": "submit_campaign", "status": "needs_reconciliation",
              "parameters": {"contract": {"project": PROJECT, "id": "c1"}}}
    home.store.put("proposals", "f1", failed)
    track_failure(home, {"id": "f1"}, RuntimeError("ssh dropped"))
    event = _last_event(home)
    assert (event["kind"], event["outcome"], event["scope"]) == ("campaign", "unconfirmed", "campaign:c1")


def test_failure_of_a_recorded_only_action_keeps_its_project_kind(tmp_path):
    home = _home(tmp_path)
    failed = {"id": "f2", "action": "browser_check", "status": "needs_reconciliation",
              "parameters": {"project": PROJECT}}
    home.store.put("proposals", "f2", failed)
    track_failure(home, {"id": "f2"}, RuntimeError("timeout"))
    event = _last_event(home)
    assert (event["kind"], event["outcome"], event["scope"]) == ("project", "unconfirmed", "browser_check:coffee")


def _failed_code_task(home, rid: str) -> None:
    params = {"project": PROJECT, "task_id": "t9"}
    home.store.put("proposals", rid, {"id": rid, "action": "code_task",
                                      "status": "needs_reconciliation", "parameters": params})


def test_code_task_failure_is_confirmed_only_by_an_independent_preflight(tmp_path):
    home = _home(tmp_path)
    _failed_code_task(home, "f3")
    track_failure(home, {"id": "f3"}, Blocked("Sandbox preflight failed: tests"))
    assert _last_event(home)["outcome"] == "unconfirmed"

    key = "w-" + digest([PROJECT, "t9"])[:40]
    home.store.put("worktrees", key, {"project": PROJECT})
    run_dir = Path(home.store.root) / "code_runs" / key
    run_dir.mkdir(parents=True)
    (run_dir / "preflight-1.json").write_text('{"passed": false, "checks": [{"name": "unit"}]}')
    _failed_code_task(home, "f4")
    track_failure(home, {"id": "f4"}, Blocked("Sandbox preflight failed: tests"))
    event = _last_event(home)
    assert (event["kind"], event["outcome"], event["independently_verified"]) == ("code", "failed", False)

    _failed_code_task(home, "f5")
    track_failure(home, {"id": "f5"}, RuntimeError("not a sandbox failure"))
    assert _last_event(home)["outcome"] == "unconfirmed"
