"""R38 P1.5: a precondition that fails before the first effect ends as `failed`.

Every case runs the real dispatcher unless a test says otherwise. A recording handler
replaces the effect phase, so a `failed` receipt also proves the handler never ran. The
post-effect cases check that a PreconditionFailed raised anywhere else still reconciles.
"""
import json
import time

import pytest

from amazonia import action_dispatch, action_preflight, actions as actions_module, project_worker
from amazonia.actions import Actions
from amazonia.chat_approvals import _execute
from amazonia.effects import checks_region, effect_ledger, no_effect, require
from amazonia.project_handoff import handoff
from amazonia.project_plan import plan_view
from amazonia.storage import Blocked, PreconditionFailed, digest
from amazonia.supervision import outcomes

PREFIX = "failed before any effect: "
MODEL = "ollama-local:fixture"


def approved(home, action, parameters, session="replay"):
    body = {"action": action, "parameters": parameters, "session": session}
    record = {"id": "p-" + digest(body)[:32], **body, "fingerprint": digest(body),
              "status": "pending", "created_at": time.time()}
    home.store.put("proposals", record["id"], record)
    return record


def execute(home, record):
    try:
        Actions(home).execute(record["id"], record["session"], record["fingerprint"])
    except Exception as exc:  # noqa: BLE001 - the saved receipt is what is checked
        record["raised"] = exc
    saved = home.store.get("proposals", record["id"])
    assert saved["status"] not in {"pending", "executing"}
    return saved


@pytest.fixture
def handlers(monkeypatch):
    """Replace every effect phase with a recorder; preflight still runs for real."""
    ran = []
    for name in action_dispatch.ACTIONS:
        monkeypatch.setitem(action_dispatch._HANDLERS, name,
                            lambda home, store, action, p: ran.append(action) or {"ok": True})
    return ran


@pytest.fixture
def worker_ready(monkeypatch, binary):
    """A selected model and a verified (placeholder) Egin binary: code_task's runtime checks pass."""
    monkeypatch.setenv("AMAZONIA_MODEL", MODEL)


def register(home, tmp_path, project="repo-1"):
    home.store.put("projects", project, {"id": project, "path": str(tmp_path), "head": "0" * 40})


def worktree_record(home, tmp_path, key="w-known"):
    home.store.put("worktrees", key, {"id": key, "project": "repo-1", "path": str(tmp_path),
                                      "branch": "amazonia/" + key, "base": "0" * 40})


CODE = {"project": "repo-1", "task_id": "fix-1", "objective": "Fix the clamp", "write": True}
CASES = [
    # code_task: local registry and parameter checks that passed the proposal schema.
    ("code_task", lambda t: {**CODE, "project": "repo-9"}, "Register the repository first"),
    ("code_task", lambda t: {**CODE, "skills": ["a", "b", "c", "d", "e", "f"]}, "at most five"),
    ("code_task", lambda t: {**CODE, "capture_entire": True}, "Native Entire capture"),
    ("code_task", lambda t: {**CODE, "model": "no-provider"}, "provider:model"),
    # Remote families: only the local host registry is consulted, never the Remote.
    ("pause_campaign", lambda t: {"host": "host-9", "id": "c-1"}, "Unknown host"),
    ("accept_campaign", lambda t: {"host": "host-9", "id": "c-1", "fingerprint": "f", "evidence": "e"},
     "Unknown host"),
    ("register_input", lambda t: {"host": "host-9", "key": "k", "path": "/x", "resources": {}}, "Unknown host"),
    ("sync_memory", lambda t: {"host": "host-9", "projects": ["repo-1"]}, "Unknown host"),
    ("pause_project", lambda t: {"host": "host-9", "project": "repo-1"}, "Unknown host"),
    # Worktree family.
    ("test_worktree", lambda t: {"key": "w-unknown", "argv": ["pytest"]}, "Unknown worktree"),
    ("test_worktree", lambda t: {"key": "w-known", "argv": ["pytest"], "timeout": 0}, "Invalid test timeout"),
    ("preview_worktree", lambda t: {"key": "w-unknown"}, "Unknown worktree"),
    ("publish_worktree", lambda t: {"key": "w-unknown", "title": "t", "body": "b", "expected_diff": "d"},
     "Unknown worktree"),
    # Local registration and evidence.
    ("register_project", lambda t: {"project": "repo-2", "directory": str(t / "missing")}, "does not exist"),
    ("import_entire_evidence", lambda t: {"path": str(t / "missing.json")}, "does not exist"),
    # Evolution, learning and memory.
    ("start_evolution", lambda t: {"policy_id": "pol-1", "task_root": str(t), "model": "m",
                                   "expected_seed_hash": "0", "expected_evaluator_hash": "0"},
     "Unknown evolution policy"),
    ("set_evolution_enabled", lambda t: {"policy_id": "pol-1", "enabled": True}, "Unknown evolution policy"),
    ("control_learning_update", lambda t: {"update": "u-1", "operation": "activate"}, "learning update"),
    ("record_method", lambda t: {"project": "repo-1", "method": "m-1", "title": "T", "scope": "S",
                                 "procedure": "P", "limitations": "L", "source_dossier": "rd-1",
                                 "review_interval_days": 30, "validation_proposal": ""},
     "research dossier must exist"),
    ("set_visualization", lambda t: {"values": {"font": "serif"}}, "Unknown visualization preference"),
    # Research: invalid parameters stop before any network request.
    ("research_dossier", lambda t: {"project": "repo-1", "question": "q", "queries": ["a"], "depth": "broad"},
     "targeted or deep"),
    ("search_literature", lambda t: {"query": " ", "limit": 8}, "bounded public literature query"),
    ("search_repositories", lambda t: {"query": "x", "limit": 50}, "bounded public software search"),
]


def assert_failed(home, record, saved, message):
    assert saved["status"] == "failed", saved.get("error")
    assert saved["error"].startswith(PREFIX) and message in saved["error"]
    assert isinstance(record["raised"], PreconditionFailed)
    assert saved["verification"]["status"] == "failed"
    assert saved["verification"]["failure"] == "precondition"
    assert saved["verification"]["approval"] == record["fingerprint"]
    assert saved["task"]["phase"] == "blocked" and "result" not in saved
    events = [e for e in home.store.items("telemetry_events") if e["subject"] == record["id"]]
    assert [e["status"] for e in events] == ["failed"]


@pytest.mark.parametrize("action,parameters,message", CASES,
                         ids=[f"{a}-{i}" for i, (a, _, _) in enumerate(CASES)])
def test_precondition_before_any_effect_fails_without_reconciliation(
        home, remote, handlers, worker_ready, tmp_path, action, parameters, message):
    register(home, tmp_path)
    worktree_record(home, tmp_path)
    record = approved(home, action, parameters(tmp_path))
    saved = execute(home, record)
    assert_failed(home, record, saved, message)
    assert handlers == [] and remote.requests == []


def test_code_task_without_a_selected_model_fails(home, handlers, monkeypatch, binary, tmp_path):
    monkeypatch.delenv("AMAZONIA_MODEL", raising=False)
    register(home, tmp_path)
    record = approved(home, "code_task", CODE)
    assert_failed(home, record, execute(home, record), "Select a model with amazonia setup")
    assert handlers == []


@pytest.mark.parametrize("binary_state", ["missing", "changed"])
def test_code_task_without_a_verified_egin_binary_fails(home, handlers, monkeypatch, tmp_path, binary_state):
    monkeypatch.setenv("AMAZONIA_MODEL", MODEL)
    monkeypatch.delenv("AMAZONIA_EGIN_BIN", raising=False)
    monkeypatch.delenv("AMAZONIA_EGIN_SHA256", raising=False)
    message = "Install the pinned Egin runtime"
    if binary_state == "changed":
        path = tmp_path / "egin"
        path.write_text("placeholder")
        monkeypatch.setenv("AMAZONIA_EGIN_BIN", str(path))
        monkeypatch.setenv("AMAZONIA_EGIN_SHA256", "0" * 64)
        message = "Egin binary digest changed"
    register(home, tmp_path)
    record = approved(home, "code_task", CODE)
    assert_failed(home, record, execute(home, record), message)
    assert handlers == []


def test_investigation_with_a_changed_batch_contract_fails(home, handlers):
    home.store.put("investigation_batches", "batch-1", {"binding": "0" * 64, "status": "running"})
    record = approved(home, "investigate_code", {"project": "repo-1", "batch_id": "batch-1", "tasks": []})
    saved = execute(home, record)
    assert saved["status"] == "failed" and "contract changed" in saved["error"] and handlers == []
    with pytest.raises(Blocked, match="Only an approved investigation"):
        Actions(home).resume_investigation(record["id"], record["session"])


def test_a_passing_preflight_reaches_the_effect_phase(home, handlers, worker_ready, tmp_path):
    register(home, tmp_path)
    record = approved(home, "code_task", CODE)
    saved = execute(home, record)
    assert saved["status"] == "completed" and handlers == ["code_task"]


def test_first_region_without_the_dispatcher_can_still_fail_cleanly(home, monkeypatch):
    # Control for the cases below: the ledger alone, with nothing before the first region.
    def checks_first(home, store, action, p):
        with checks_region():
            raise PreconditionFailed("Register the repository first")
    monkeypatch.setattr(actions_module, "dispatch_action", checks_first)
    assert execute(home, approved(home, "code_task", CODE))["status"] == "failed"


# --- A PreconditionFailed after a possible effect still reconciles -----------------

def handler(monkeypatch, action, body):
    monkeypatch.setitem(action_dispatch._HANDLERS, action, body)


def test_precondition_failed_in_the_effect_phase_reconciles(home, monkeypatch, worker_ready, tmp_path):
    # The real dispatcher: preflight passes, then the handler writes and raises the typed error.
    register(home, tmp_path)

    def effect_then_precondition(home, store, action, p):
        store.put("fixture_effects", "submitted", {"proposal": action})
        raise PreconditionFailed("Register the repository first")
    handler(monkeypatch, "code_task", effect_then_precondition)
    saved = execute(home, approved(home, "code_task", CODE))
    assert saved["status"] == "needs_reconciliation" and home.store.get("fixture_effects", "submitted")


def test_handler_region_after_the_dispatch_preflight_reconciles(home, monkeypatch, worker_ready, tmp_path):
    # The production path: the dispatcher's region always comes first, so a region inside a
    # handler, here after an effect the ledger cannot see, never claims "no effect".
    register(home, tmp_path)

    def unmarked_effect_then_region(home, store, action, p):
        (tmp_path / "unmarked-effect.txt").write_text("not a store write")
        with checks_region():
            raise PreconditionFailed("Register the repository first")
    handler(monkeypatch, "code_task", unmarked_effect_then_region)
    saved = execute(home, approved(home, "code_task", CODE))
    assert saved["status"] == "needs_reconciliation" and "Register the repository" in saved["error"]


def test_region_after_a_store_write_reconciles(home, monkeypatch):
    # Without the dispatcher: a marked write before the first region forfeits the claim.
    def write_then_region(home, store, action, p):
        store.put("fixture_effects", "submitted", {"proposal": action})
        with checks_region():
            raise PreconditionFailed("Register the repository first")
    monkeypatch.setattr(actions_module, "dispatch_action", write_then_region)
    saved = execute(home, approved(home, "code_task", CODE))
    assert saved["status"] == "needs_reconciliation"


def test_second_region_reconciles_even_after_an_unmarked_effect(home, monkeypatch, tmp_path):
    # Only the first region counts, so an effect the ledger cannot see still reconciles.
    def checks_then_effect_then_region(home, store, action, p):
        with checks_region():
            pass
        (tmp_path / "unmarked-effect.txt").write_text("not a store write")
        with checks_region():
            raise PreconditionFailed("Register the repository first")
    monkeypatch.setattr(actions_module, "dispatch_action", checks_then_effect_then_region)
    saved = execute(home, approved(home, "code_task", CODE))
    assert saved["status"] == "needs_reconciliation"


@pytest.mark.parametrize("effect", ["store", "remote", "process"])
def test_effect_inside_the_checks_region_reconciles(home, remote, monkeypatch, effect):
    def careless_check(home, store, p):
        if effect == "store":
            store.put("fixture_effects", "submitted", {"proposal": "x"})
        elif effect == "remote":
            from amazonia.process import Result
            from amazonia.remote_transport import Remote
            # A scripted runner: no SSH. The request itself counts as a possible effect.
            with pytest.raises(Blocked):
                Remote(home.host("host-1"), runner=lambda *a, **k: Result(255, "", "reset")).request("pause")
        else:
            from amazonia.process import run
            import sys
            run([sys.executable, "-c", "pass"])
        raise PreconditionFailed("Unknown host")
    monkeypatch.setitem(action_preflight._CHECKS, "pause_campaign", careless_check)
    saved = execute(home, approved(home, "pause_campaign", {"host": "host-1", "id": "c-1"}))
    assert saved["status"] == "needs_reconciliation"


@pytest.mark.parametrize("error", [KeyError("host"), OSError("disk unavailable"),
                                   json.JSONDecodeError("Expecting value", "", 0),
                                   UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte")],
                         ids=["KeyError", "OSError", "corrupt-json", "corrupt-text"])
def test_other_errors_in_preflight_and_require_still_reconcile(home, monkeypatch, error):
    def lookup():
        raise error

    def broken_check(home, store, p):
        require(lookup)
    monkeypatch.setitem(action_preflight._CHECKS, "pause_campaign", broken_check)
    saved = execute(home, approved(home, "pause_campaign", {"host": "host-1", "id": "c-1"}))
    assert saved["status"] == "needs_reconciliation" and saved["error"] == str(error)


def test_resumed_code_task_never_claims_no_effect(home, tmp_path):
    # A resumed run may follow effects of its first attempt, even if preflight now fails.
    record = approved(home, "code_task", CODE)
    record.update(status="needs_reconciliation", started_at=time.time())
    home.store.put("proposals", record["id"], record)
    home.store.put("worker_runs", "w-" + digest(["repo-1", "fix-1"])[:40], {"status": "ready_to_verify"})
    with pytest.raises(PreconditionFailed):
        Actions(home).resume_code(record["id"], record["session"])
    assert home.store.get("proposals", record["id"])["status"] == "needs_reconciliation"


def test_ledger_honours_only_the_first_clean_region():
    first = PreconditionFailed("first")
    with effect_ledger() as ledger:
        with pytest.raises(PreconditionFailed):
            with checks_region():
                with checks_region():  # nested regions belong to the enclosing one
                    raise first
    assert no_effect(ledger, first)
    assert not no_effect(ledger, PreconditionFailed("another instance"))
    assert not no_effect(None, first)
    later = PreconditionFailed("later")
    with effect_ledger() as ledger:
        with checks_region():
            pass
        with pytest.raises(PreconditionFailed):
            with checks_region():
                raise later
    assert not no_effect(ledger, later)
    outside = PreconditionFailed("outside")
    with pytest.raises(PreconditionFailed):
        with checks_region():  # no ledger: an ordinary Blocked
            raise outside
    assert isinstance(outside, Blocked)


# --- Status semantics ---------------------------------------------------------------

def test_failed_proposal_is_terminal_and_a_new_proposal_works(home, monkeypatch, worker_ready, tmp_path):
    actions = Actions(home)
    proposal = actions.propose("code_task", {**CODE, "model": MODEL}, "replay")
    ran = []
    monkeypatch.setattr(project_worker, "run_worker", lambda store, **kw: ran.append(kw) or {"ok": True})
    with pytest.raises(PreconditionFailed):
        actions.execute(proposal["id"], "replay", proposal["fingerprint"])
    assert actions.get(proposal["id"], "replay")["status"] == "failed" and ran == []
    with pytest.raises(Blocked, match="Approval does not match a pending proposal"):
        actions.execute(proposal["id"], "replay", proposal["fingerprint"])
    with pytest.raises(Blocked, match="Only an interrupted approved coding task"):
        actions.resume_code(proposal["id"], "replay")
    with pytest.raises(Blocked, match="no longer pending"):
        actions.reject(proposal["id"], "replay")
    assert proposal["id"] not in {row["id"] for row in actions.pending("replay")}
    register(home, tmp_path)
    again = actions.propose("code_task", {**CODE, "model": MODEL}, "replay")
    assert again["id"] != proposal["id"]
    actions.execute(again["id"], "replay", again["fingerprint"])
    assert actions.get(again["id"], "replay")["status"] == "completed" and len(ran) == 1


def test_receipts_and_action_history_show_failed(home, core_call, handlers):
    record = approved(home, "pause_campaign", {"host": "host-9", "id": "c-1"})
    execute(home, record)
    failed, receipt = core_call("action_history", {"scope": "result", "proposal_id": record["id"]})
    assert not failed and receipt["status"] == "failed"
    assert receipt["error"] == PREFIX + "Unknown host"
    assert receipt["verification"]["failure"] == "precondition"
    assert "Nothing was executed" in receipt["verification"]["next_step"]
    failed, recent = core_call("action_history", {"scope": "recent"})
    assert not failed and {"id": record["id"], "action": "pause_campaign", "status": "failed"} in recent
    rows = outcomes([home.store.get("proposals", record["id"])])
    assert rows[0]["status"] == "failed" and rows[0]["verification"] == "failed"


def test_project_plan_and_handoff_show_a_failed_task(home, handlers):
    record = approved(home, "code_task", {**CODE, "project": "repo-9"})
    execute(home, record)
    home.store.put("project_plans", "repo-9", {"project": "repo-9", "revision": 1, "tasks": [
        {"id": "t-1", "objective": "Fix the clamp", "depends_on": [], "proposal": record["id"],
         "fingerprint": record["fingerprint"]}]})
    actions = Actions(home)
    task, = plan_view(actions, "repo-9")["tasks"]
    assert task["status"] == "failed" and task["evidence"] == "failed"
    text = handoff(actions, "repo-9")
    assert "Task t-1 (failed)" in text and "propose a new action" in text


class Terminal:
    def __init__(self):
        self.lines = []

    def activity(self, label):
        import contextlib
        return contextlib.nullcontext()

    def line(self, text, style=None):
        self.lines.append(text)

    def json(self, value):
        self.lines.append(value)


def test_terminal_reports_that_nothing_was_executed(home, handlers):
    record = approved(home, "pause_campaign", {"host": "host-9", "id": "c-1"})
    terminal = Terminal()
    follow_up = _execute(record, record["id"], record["session"], Actions(home), terminal)
    assert "failed before any effect" in follow_up and "nothing was executed" in follow_up
    assert "Never replay" not in follow_up
    assert any("nothing was executed" in str(line) for line in terminal.lines)
