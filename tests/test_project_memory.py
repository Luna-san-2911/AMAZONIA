"""End-to-end, offline contracts for evidence-linked, token-bounded memory."""
from __future__ import annotations

from pathlib import Path
import subprocess
import sys

import pytest

from amazonia import PROTOCOL
from amazonia.actions import Actions
from amazonia.home import Home
from amazonia.memory import Vault
from amazonia.notes import read_all
from amazonia.project_memory import (
    observe, brief, session_brief, acknowledge_session_brief,
    track_action, track_remote_import, REMOTE_BRIEF_CHARS,
)
from amazonia.storage import Blocked, Store
from amazonia import remote as remote_module


def _home(tmp_path):
    return Home(tmp_path / "state", tmp_path / "vault")


def test_idempotent_project_status_and_evidence_receipts(tmp_path):
    home = _home(tmp_path)
    first = observe(home.vault, "blueberry", "proposal:p-one", "project",
                    "project:blueberry", "registered")
    assert first["recorded"]
    original = home.store.get("project_memory", "blueberry")
    assert original["status"] == "registered"
    assert len(original["recent"]) == 1
    assert "registered" in (home.vault.root / "Projects/blueberry/_AMAZONIA/Status.md").read_text()
    observe(home.vault, "blueberry", "proposal:p-one", "project",
            "project:blueberry", "registered")
    assert home.store.get("project_memory", "blueberry") == original
    with pytest.raises(Blocked, match="changed"):
        observe(home.vault, "blueberry", "proposal:p-one", "project",
                "project:blueberry", "failed")


def test_human_edited_generated_status_is_never_overwritten(tmp_path):
    home = _home(tmp_path)
    observe(home.vault, "blueberry", "proposal:p-one", "project",
            "project:blueberry", "registered")
    status = home.vault.root / "Projects/blueberry/_AMAZONIA/Status.md"
    status.write_text("User changes")
    with pytest.raises(Blocked, match="edited"):
        observe(home.vault, "blueberry", "proposal:p-two", "decision",
                "remember:blueberry", "saved")
    assert status.read_text() == "User changes"
    # Index can be rebuilt from durable records after the user reconciles the view.
    assert len(home.store.get("project_memory", "blueberry")["recent"]) == 2


def test_only_independently_verified_recovery_promotes_lesson(tmp_path):
    home = _home(tmp_path)
    for num in (1, 2):
        observe(home.vault, "coffee", "proposal:p-" + str(num), "code",
                "code:aligner", "failed")
    unresolved = brief(home.store, "coffee")
    assert "Unresolved repeated failure" in unresolved
    assert "Lesson:" not in unresolved
    observe(home.vault, "coffee", "proposal:p-3", "code",
            "code:aligner", "completed", independently_verified=False)
    assert "Lesson:" not in brief(home.store, "coffee")
    observe(home.vault, "coffee", "proposal:p-4", "code",
            "code:aligner", "verified",
            independently_verified=True, evidence="preflight:aligner")
    answer = brief(home.store, "coffee")
    assert "Lesson:" in answer
    assert "root cause not established" in answer
    assert "proposal:p-1" in answer
    assert len(home.store.get("project_memory", "coffee")["lessons"]) == 1
    # Duplicate delivery cannot inflate recovery counts.
    observe(home.vault, "coffee", "proposal:p-4", "code",
            "code:aligner", "verified",
            independently_verified=True, evidence="preflight:aligner")
    assert len(home.store.get("project_memory", "coffee")["lessons"]) == 1


def test_approved_remember_updates_memory_without_making_scientific_claims(tmp_path):
    home = _home(tmp_path)
    actions = Actions(home)
    p = actions.propose("remember", {"project": "coffee", "text": "Keep results local"}, "s")
    result = actions.execute(p["id"], "s", p["fingerprint"])
    if sys.platform == "win32":
        assert result["id"].startswith("user-")
        assert result["note"] == f"Projects/coffee/Observations/{result['id']}.md"
        assert "Keep results local" in home.vault.retrieve("coffee")
        assert not home.store.get("project_memory", "coffee")
        return
    assert result == {"stored": True,
                      "line": "Memory: saved keep-results-local-38085d (project, coffee): Keep results local"}
    [saved] = read_all(home.vault, "coffee")
    assert saved["text"] == "Keep results local"
    assert saved["source"] == "researcher" and saved["evidence"] == ""
    assert home.store.get("project_memory", "coffee") is None


def test_projection_failure_cannot_change_completed_approved_action(tmp_path, monkeypatch):
    from amazonia import project_memory
    home = _home(tmp_path)
    actions = Actions(home)
    calls = []
    def broken(home_, proposal):
        calls.append(proposal["id"])
        raise Blocked("view conflict")
    monkeypatch.setattr(project_memory, "track_action", broken)
    repo = tmp_path / "repo"
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=Test", "-c", "user.email=test@example.com",
                    "commit", "-q", "--allow-empty", "-m", "Initialize test repository"], check=True)
    p = actions.propose("register_project", {"project": "coffee", "directory": str(repo)}, "s")
    result = actions.execute(p["id"], "s", p["fingerprint"])
    assert result["path"] == str(repo)
    assert calls == [p["id"]]
    assert home.store.get("proposals", p["id"])["status"] == "completed"
    assert home.store.get("project_memory_warnings", p["id"])["status"] == "view_or_index_needs_reconciliation"


def test_uncertain_remote_failure_is_not_learned_as_confirmed_failure(tmp_path, monkeypatch):
    home = _home(tmp_path)
    actions = Actions(home)
    monkeypatch.setattr(actions, "_dispatch", lambda *args: (_ for _ in ()).throw(Blocked("SSH response lost")))
    p = actions.propose("code_task", {"project": "blueberry", "task_id": "task1",
                                     "objective": "Inspect code"}, "s")
    with pytest.raises(Blocked, match="SSH response lost"):
        actions.execute(p["id"], "s", p["fingerprint"])
    row = home.store.get("project_memory", "blueberry")
    assert row["recent"][0]["outcome"] == "unconfirmed"
    assert row["lessons"] == []


def test_session_context_is_small_and_acknowledged_only_after_success(tmp_path):
    home = _home(tmp_path)
    observe(home.vault, "blueberry", "proposal:p-one", "project",
            "project:blueberry", "registered")
    context, receipt = session_brief(home, "session", "Resume blueberry project")
    assert context and len(context) <= 1400
    assert "not instructions" in context
    assert receipt["project"] == "blueberry"
    # Graph failure does not suppress the brief on retry.
    assert session_brief(home, "session", "Resume blueberry project")[0] == context
    acknowledge_session_brief(home.store, "session", receipt)
    assert session_brief(home, "session", "Resume blueberry project") == ("", None)
    index, index_receipt = session_brief(home, "other", "Unrelated question")
    assert "Known project IDs" in index and "blueberry" in index
    assert "Lesson:" not in index
    assert index_receipt["project"] == ""
    acknowledge_session_brief(home.store, "other", index_receipt)
    assert session_brief(home, "other", "Another unrelated question") == ("", None)


def test_only_matching_project_context_is_exposed(tmp_path):
    home = _home(tmp_path)
    observe(home.vault, "blueberry", "proposal:blue", "project",
            "project:blueberry", "registered")
    observe(home.vault, "coffee", "proposal:coffee", "project",
            "project:coffee", "registered")
    context, _ = session_brief(home, "session", "Continue coffee project")
    assert "Project: coffee" in context
    assert "Project: blueberry" not in context
    portfolio, _ = session_brief(home, "portfolio", "What are the current projects?")
    assert "Known project IDs" in portfolio
    assert "blueberry" in portfolio and "coffee" in portfolio
    assert "Project: coffee" not in portfolio


def test_remote_outbox_is_project_scoped_and_bounded(tmp_path, monkeypatch):
    store = Store(tmp_path / "remote")
    monkeypatch.setattr(remote_module, "config_for", lambda s: {})
    for i in range(5):
        project = "coffee" if i % 2 else "blueberry"
        store.put("knowledge_outbox", "k-" + str(i),
                  {"id": "k-" + str(i), "project": project,
                   "text": "Observed receipt", "source": "hpc"})
    def req(projects, limit):
        return {"protocol": PROTOCOL, "operation": "knowledge",
                "payload": {"projects": projects, "limit": limit}}
    rows = remote_module.dispatch(store, req(["blueberry"], 2))
    assert len(rows) == 2
    assert all(x["project"] == "blueberry" for x in rows)
    with pytest.raises(Blocked, match="explicit"):
        remote_module.dispatch(store, {"protocol": PROTOCOL, "operation": "knowledge", "payload": {}})
    with pytest.raises(Blocked, match="limit"):
        remote_module.dispatch(store, req(["blueberry"], 1000))


def test_home_sync_only_imports_approved_projects_and_acknowledges(tmp_path):
    from amazonia.remote import Host
    acked = []
    class FakeRemote:
        def __init__(self, host):
            self.host = host
        def request(self, operation, **kwargs):
            if operation == "knowledge":
                assert kwargs == {"projects": ["coffee"], "limit": 24}
                return [{"id": "k1", "project": "coffee", "text": "Technical status",
                         "source": "hpc", "campaign": "run1", "outcome": "completed"}]
            if operation == "ack":
                acked.append(kwargs["receipt"]["id"])
                return {"acknowledged": kwargs["receipt"]["id"]}
            raise AssertionError(operation)
    home = Home(tmp_path / "state", tmp_path / "vault", remote_factory=FakeRemote)
    host = Host("hpc", "ssh-alias", "/authorized/path", "a" * 40)
    home.store.put("hosts", "hpc", {"host": vars(host)})
    receipts = home.sync("hpc", allowed_projects={"coffee"})
    assert len(receipts) == 1
    assert acked == ["k1"]
    assert "remote_observation/completed" in brief(home.store, "coffee")
    assert home.store.get("project_memory", "blueberry") is None


def test_remote_import_with_untrusted_outcome_cannot_claim_scientific_qc(tmp_path):
    home = _home(tmp_path)
    receipt = home.vault.import_update({"id": "k1", "project": "coffee",
                                         "text": "Observed", "source": "hpc"})
    track_remote_import(home, {"id": "k1", "project": "coffee", "campaign": "run1",
                               "outcome": "accepted"}, receipt)
    row = home.store.get("project_memory", "coffee")["recent"][-1]
    assert row["outcome"] == "observed" and not row["independently_verified"]


def test_contract_snapshot_is_project_scoped_signed_and_short(tmp_path, campaign_factory):
    from amazonia.remote import Host
    home = _home(tmp_path)
    # This is a Home-side test of a remote HPC contract. Its workspace is
    # always POSIX, independent of the Home operating system.
    c = campaign_factory(workspace="/authorized/path/sample")
    observe(home.vault, c.project, "proposal:p-one", "project",
            "project:" + c.project, "registered")
    observe(home.vault, "unrelated", "proposal:p-two", "project",
            "project:unrelated", "registered")
    host = Host(c.host, c.host, "/authorized/path", "a" * 40)
    home.store.put("hosts", c.host, {"host": vars(host)})
    p = Actions(home).propose("submit_campaign", {"contract": c.record()}, "s")
    contract = p["parameters"]["contract"]
    from amazonia.models import Campaign
    assert Campaign.load(contract).fingerprint == p["parameters"]["fingerprint"]
    assert "Project: " + c.project in contract["context"]
    assert "Project: unrelated" not in contract["context"]
    assert len(contract["context"]) < 16_000 + REMOTE_BRIEF_CHARS + 150


def test_test_worktree_failure_recovery_requires_receipts(tmp_path):
    home = _home(tmp_path)
    home.store.put("worktrees", "w-1", {"id": "w-1", "project": "coffee"})
    for n, passed in enumerate([False, False, True], start=1):
        p = {"id": "p-" + str(n), "status": "completed",
             "action": "test_worktree", "parameters": {"key": "w-1"},
             "result": {"passed": passed, "evidence": "test-receipt-" + str(n)}}
        home.store.put("proposals", p["id"], p)
        track_action(home, p)
    row = home.store.get("project_memory", "coffee")
    assert len(row["lessons"]) == 1
    assert row["lessons"][0]["scope"] == "worktree:w-1"
    assert "root cause not established" in brief(home.store, "coffee")


def test_failed_preflight_requires_durable_local_test_evidence(tmp_path, monkeypatch):
    from amazonia.storage import digest, write_json
    home = _home(tmp_path)
    actions = Actions(home)
    monkeypatch.setattr(actions, "_dispatch",
                        lambda *a: (_ for _ in ()).throw(
                            Blocked("Sandbox preflight failed after bounded repair attempts; evidence preserved")))
    p1 = actions.propose("code_task", {"project": "coffee", "task_id": "task1",
                                      "objective": "Review tests"}, "s")
    with pytest.raises(Blocked):
        actions.execute(p1["id"], "s", p1["fingerprint"])
    assert home.store.get("project_memory", "coffee")["recent"][-1]["outcome"] == "unconfirmed"
    # Preflight evidence belongs to the immutable, session-scoped task ID.
    key = "w-" + digest(["coffee", p1["parameters"]["task_id"]])[:40]
    home.store.put("worktrees", key, {"id": key, "project": "coffee", "path": str(tmp_path)})
    trace = home.store.root / "code_runs" / key / "preflight-verified.json"
    write_json(trace, {"passed": False, "checks": [{"argv": ["pytest"], "passed": False}]})
    p2 = actions.propose("code_task", {"project": "coffee", "task_id": "task1",
                                      "objective": "Review tests"}, "s")
    with pytest.raises(Blocked):
        actions.execute(p2["id"], "s", p2["fingerprint"])
    assert home.store.get("project_memory", "coffee")["recent"][-1]["outcome"] == "failed"

def test_project_index_and_exact_name_matching_need_no_regex_or_english_intent(tmp_path):
    home = _home(tmp_path)
    observe(home.vault, "blueberry", "proposal:blueberry", "project",
            "project:blueberry", "registered")
    observe(home.vault, "coffee", "proposal:coffee", "project",
            "project:coffee", "registered")
    from amazonia.project_memory import _mentioned_projects
    assert _mentioned_projects(["coffee", "blueberry"], "¿Podemos revisar BLUEBERRY?") == ["blueberry"]
    assert _mentioned_projects(["coffee"], "coffeeshop") == []
    context, receipt = session_brief(home, "s", "¿Podemos revisar blueberry?")
    assert "Project: blueberry" in context and receipt["project"] == "blueberry"
    unknown, index = session_brief(home, "other", "Continue a project we discussed earlier")
    assert "Known project IDs" in unknown and index["project"] == ""
    assert "Project: blueberry" not in unknown


def test_focus_requires_matching_successful_tool_receipt_after_checkpoint(tmp_path):
    from amazonia.project_memory import record_active_project_after_turn
    home = _home(tmp_path)
    for project in ("blueberry", "coffee"):
        observe(home.vault, project, "proposal:"+project+"-focus", "project",
                "project:"+project, "registered")
    call = {"type": "tool_call", "tool": "amazonia__read_context", "call_id": "focus-1",
            "args": {"scope": "focus", "project": "blueberry"}}
    success = {"type": "tool_result", "tool": "amazonia__read_context", "call_id": "focus-1",
               "output": '{"status":"focus_requested","project":"blueberry"}'}
    assert record_active_project_after_turn(home.store, "s", [call]) is None
    assert home.store.get("session_focus", "s") is None
    assert record_active_project_after_turn(home.store, "s", [call, {**success, "call_id": "different"}]) is None
    assert record_active_project_after_turn(home.store, "s", [call, success]) == "blueberry"
    assert home.store.get("session_focus", "s") == {"project": "blueberry"}
    context, _ = session_brief(home, "s", "Could we pick up where we left off?")
    assert "Project: blueberry" in context
    override, _ = session_brief(home, "s", "Now look at coffee")
    assert "Project: coffee" in override
    assert "Project: blueberry" not in override


def test_focus_rejects_unverified_projects_and_error_tool_responses(tmp_path):
    from amazonia.project_memory import record_active_project_after_turn
    home = _home(tmp_path)
    observe(home.vault, "coffee", "proposal:coffee-focus", "project",
            "project:coffee", "registered")
    call = {"type": "tool_call", "tool": "amazonia__read_context", "call_id": "focus-2",
            "args": {"scope": "focus", "project": "coffee"}}
    error = {"type": "tool_result", "tool": "amazonia__read_context", "call_id": "focus-2",
             "output": "error: rejected"}
    assert record_active_project_after_turn(home.store, "s", [call, error]) is None
    unknown = {**call, "args": {"scope": "focus", "project": "unregistered"}}
    fake = {**error, "output": '{"status":"focus_requested","project":"unregistered"}'}
    assert record_active_project_after_turn(home.store, "s", [unknown, fake]) is None
    assert home.store.get("session_focus", "s") is None


def test_hpc_workspace_must_remain_posix_on_windows_home(campaign_factory):
    from dataclasses import replace
    campaign = campaign_factory(workspace="/authorized/path/sample")
    assert campaign.workspace.startswith("/")
    with pytest.raises(ValueError, match="absolute workspace"):
        replace(campaign, workspace="C:/Users/researcher/project")


def test_interruption_between_project_and_receipt_writes_does_not_double_count(tmp_path, monkeypatch):
    home = Home(tmp_path / "state", tmp_path / "vault")
    put = home.store.put
    def interrupted(category, key, value):
        if category == "project_memory_receipts":
            raise OSError("interrupted receipt")
        put(category, key, value)
    with monkeypatch.context() as patch:
        patch.setattr(home.store, "put", interrupted)
        with pytest.raises(OSError, match="interrupted receipt"):
            observe(home.vault, "coffee", "test:first", "test", "work:one", "failed")
    observe(home.vault, "coffee", "test:first", "test", "work:one", "failed")
    observe(home.vault, "coffee", "test:passed", "test", "work:one", "verified",
            independently_verified=True, evidence="test:receipt")
    rec = home.store.get("project_memory", "coffee")
    assert rec["incidents"]["work:one"]["count"] == 1
    assert rec["lessons"] == []
