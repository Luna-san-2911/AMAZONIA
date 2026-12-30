"""Stage A: approved-action outcomes (precondition behavior) and readable status (readable status).

Pure Python on a Home with a scripted fake Remote. The dispatcher is replaced only to
reach a real raise site (``git_worktrees.prepare_worktree``) or to inject a fault
after a recorded effect.
"""
import json
import re
import time

import pytest

from amazonia import action_dispatch, actions as actions_module, project_worker
from amazonia.actions import Actions
from amazonia.git_worktrees import git, prepare_worktree, register_project
from amazonia.storage import Blocked, digest
from amazonia.telemetry import report_event


def approved(home, action, parameters, session="replay"):
    body = {"action": action, "parameters": parameters, "session": session}
    record = {"id": "p-" + digest(body)[:32], **body, "fingerprint": digest(body),
              "status": "pending", "created_at": time.time()}
    home.store.put("proposals", record["id"], record)
    return record


def execute(home, record):
    try:
        Actions(home).execute(record["id"], record["session"], record["fingerprint"])
    except Exception:
        pass
    saved = home.store.get("proposals", record["id"])
    assert saved["status"] not in {"pending", "executing"}
    return saved


def code_task(home):
    return approved(home, "code_task", {"project": "repo-1", "task_id": "fix-1",
                                        "objective": "Fix the clamp", "write": True})


def worktree(store, p):
    return prepare_worktree(store, p["project"], p["task_id"])


def test_code_task_on_unregistered_repository_fails_without_reconciliation(home, monkeypatch, binary):
    # The real dispatcher with only the handler replaced by the raise site it would reach
    # (prepare_worktree for an unknown project): the code_task preflight stops first. The
    # post-effect guards below keep ending as needs_reconciliation.
    monkeypatch.setenv("AMAZONIA_MODEL", "ollama-local:fixture")
    monkeypatch.setitem(action_dispatch._HANDLERS, "code_task",
                        lambda home, store, action, p: worktree(store, p))
    saved = execute(home, code_task(home))
    assert saved["status"] == "failed" and "Register the repository first" in saved["error"]


def effect_then(raise_it):
    def dispatch(home, store, action, p):
        store.put("fixture_effects", "submitted", {"proposal": action})
        raise_it(store, p)
    return dispatch


def fail_with(exc):
    def raise_it(store, p):
        raise exc
    return raise_it


@pytest.mark.parametrize("raise_it", [
    fail_with(ConnectionResetError("connection to host-1:22 reset")),
    fail_with(Blocked("Scheduler outcome unknown; reconcile")),
], ids=["ssh-drop", "blocked"])
def test_failure_after_a_possible_effect_still_reconciles(home, monkeypatch, raise_it):
    monkeypatch.setattr(actions_module, "dispatch_action", effect_then(raise_it))
    assert execute(home, code_task(home))["status"] == "needs_reconciliation"


def test_worker_contract_conflict_with_an_existing_worktree_fails_cleanly(home, monkeypatch, tmp_path):
    # The worktree exists and a prior run is recorded under a different contract. worker continuation behavior:
    # run_worker refuses under the project lock before prepare_worktree, after reads only
    # (effects.reads), so the refusal is a no-effect failure and the proposal ends `failed`.
    # The fake dispatcher skips preflight, so this is run_worker's own backstop.
    repo = tmp_path / "repo"
    repo.mkdir()
    for args in (("init", "-q"), ("-c", "user.name=fixture", "-c", "user.email=fixture@example.invalid",
                                  "commit", "-q", "--allow-empty", "-m", "base")):
        git(repo, *args)
    register_project(home.store, "repo-1", str(repo))
    key = "w-" + digest(["repo-1", "fix-1"])[:40]
    # worker continuation behavior: a run recorded without its worktree is refused before prepare_worktree; here the
    # unfinished run's worktree exists, as it would after that run started.
    prepare_worktree(home.store, "repo-1", "fix-1")
    home.store.put("worker_runs", key, {"contract": "0" * 64, "status": "running"})
    monkeypatch.setattr(project_worker, "approved_default", lambda root, model: "ollama-local:fixture")
    monkeypatch.setattr(project_worker, "verified_binary", lambda store: None)
    monkeypatch.setattr(actions_module, "dispatch_action",
                        lambda home, store, action, p: project_worker.run_worker(store, **p))
    saved = execute(home, code_task(home))
    assert (home.store.root / "worktrees" / key).is_dir() and home.store.get("worktrees", key)
    assert saved["status"] == "failed" and "contract differs" in saved["error"]


def test_missing_recorded_worktree_still_reconciles(home, monkeypatch, tmp_path):
    # prepare_worktree's post-effect path: a recorded worktree whose directory is gone.
    home.store.put("projects", "repo-1", {"path": str(tmp_path)})
    home.store.put("worktrees", "w-" + digest(["repo-1", "fix-1"])[:40], {"path": "missing"})
    monkeypatch.setattr(actions_module, "dispatch_action", lambda home, store, action, p: worktree(store, p))
    saved = execute(home, code_task(home))
    assert saved["status"] == "needs_reconciliation" and "reconcile" in saved["error"]


EPOCH = re.compile(r"(?<![\w.])1\d{9}(?:\.\d+)?(?![\w.])")


def raw_activity(core_call):
    """Raw records on request; assumes readable status reuses the existing `key` parameter (binding-safe)."""
    return core_call("inspect_status", {"scope": "activity", "key": "raw"})


def test_activity_status_is_readable_and_bounded(home, core_call):
    for index in range(40):
        report_event(home.store, "egin_turn", f"chat-{index:04d}", status="completed", metrics={
            "model_calls": 3, "tool_calls": 5, "prompt_tokens": 12000 + index, "completion_tokens": 400,
            "cached_tokens": 0, "reasoning_tokens": 300, "context_bytes": 50000,
            "context_utilization_pct": 40.5})
    failed, status = core_call("inspect_status", {"scope": "activity"})
    text = json.dumps(status, ensure_ascii=False)
    assert not failed
    assert EPOCH.findall(text) == []
    assert re.search(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}", text)
    assert re.search(r'"age[\w]*"\s*:|\bago\b', text)
    # The 30 raw records are about 12 kB on main; the default summary must be at most half.
    assert len(text) <= 6000
    failed, raw = raw_activity(core_call)
    assert not failed and all(f"chat-{index:04d}" in json.dumps(raw) for index in range(10, 40))
