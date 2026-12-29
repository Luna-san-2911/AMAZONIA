"""F3.4: a code_task continues in its own worktree, and inspect_local reads AMAZONIA worktrees.

Offline: a real Git repository and worktree, a scripted EginSession (no model, no network)
and the R38 Home fixture. No tool spec changes, so the pinned specs digest still holds.
R38 records come from fixtures/r38_worker_records.json (see generate_r38_worker_records.py).
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

import pytest

from amazonia import local_inspection, project_worker as worker
from amazonia.actions import Actions
from amazonia.core_tools import create_tools
from amazonia.egin_bridge import Capabilities
from amazonia.git_worktrees import git, register_project
from amazonia.resume_rules import code_checkpoint
from amazonia.session_registry import scoped_code_task_id
from amazonia.storage import Blocked, PreconditionFailed, digest
from amazonia.tool_errors import ToolError
from amazonia.worker_continuation import MAX_RUNS, auto_ran
from r38.conftest import binary  # noqa: F401 - placeholder Egin binary fixture

HOME_SPECS_SHA256 = "49b2fc4ce6217fcbe939ec267e7cc6bbb9033f8d414c1fca336533668d0981c9"
HINT = "To continue this work, propose code_task with task_id=fix-1 and a new objective."
R38 = json.loads((Path(__file__).parent / "fixtures" / "r38_worker_records.json").read_text(encoding="utf-8"))


class Crash(BaseException):
    """A killed process: escapes run_worker's handlers, leaving the durable cursor as it was."""


@pytest.fixture
def repo(home, tmp_path):
    path = tmp_path / "repo"
    path.mkdir()
    (path / "README.md").write_text("fixture\n")
    git(path, "init", "-q")
    git(path, "add", "README.md")
    git(path, "-c", "user.name=fixture", "-c", "user.email=fixture@example.invalid", "commit", "-q", "-m", "base")
    register_project(home.store, "repo-1", str(path))
    return path


@pytest.fixture
def scripted(monkeypatch):
    """Each turn writes one file named by the objective's first word and records what it saw."""
    seen, control = [], {"crash": False}

    class Session:
        def __init__(self, store, session, selection, instructions, functions):
            self.session = session
            self.tools = {f.__name__: f for f in functions}

        def turn(self, prompt, *, timeout, max_steps=30):
            seen.append((self.session, str(self.tools["list_code"]()), prompt.split("\n")[0]))
            if control["crash"]:
                raise Crash()
            name = prompt.split()[0].lower() + ".txt"
            self.tools["write_code"](name, prompt.split("\n")[0] + "\n")
            for path, text in control.pop("extra", {}).items():
                try:
                    self.tools["write_code"](path, text)
                except ToolError as refused:  # the edit guard asks to confirm removed definitions
                    if refused.details["code"] != "OPERATION_BLOCKED":
                        raise
                    self.tools["write_code"](path, text)
            return {"text": "wrote " + name, "turn_events": [], "stats": {}}

    monkeypatch.setattr(worker, "EginSession", Session)
    monkeypatch.setattr(worker, "approved_default", lambda root, model: "ollama-local:fixture")
    monkeypatch.setattr(worker, "verified_binary", lambda store: None)
    return seen, control


def run(home, objective, task_id="fix-1", **extra):
    """A dispatch from an approved proposal (only those continue); `_proposal` defaults to one."""
    extra.setdefault("_proposal", "p-" + digest(objective)[:8])
    return worker.run_worker(home.store, project="repo-1", task_id=task_id, objective=objective, write=True, **extra)


def key(task_id="fix-1"):
    return "w-" + digest(["repo-1", task_id])[:40]


def objectives(scripted):
    return [row[2] for row in scripted[0]]


def test_continuation_sees_the_previous_runs_file(home, repo, scripted):
    first = run(home, "Alpha first step", _proposal="p-a")
    root = Path(first["worktree"]["path"])
    assert (root / "alpha.txt").read_text() == "Alpha first step\n"
    second = run(home, "Beta builds on alpha", _proposal="p-b")
    assert second["worktree"]["path"] == str(root)
    assert (root / "alpha.txt").exists() and (root / "beta.txt").exists()
    assert "alpha.txt" in scripted[0][1][1]
    record = home.store.get("worker_runs", key())
    assert record["status"] == "completed" and record["run"] == 1 and record["proposal"] == "p-b"
    assert record["objective_sha256"] == digest("Beta builds on alpha")
    assert record["objective_excerpt"] == "Beta builds on alpha" and "objective" not in record
    assert record["start"]["git_head"] == first["worktree"]["base"]
    [entry] = record["history"]
    assert entry["run"] == 0 and entry["proposal"] == "p-a" and entry["status"] == "completed"
    assert entry["objective_sha256"] == digest("Alpha first step") and entry["contract"]
    # Each run has its own Egin checkpoint, so a new objective never meets an old binding.
    assert scripted[0][0][0] == key() and scripted[0][1][0] == key() + "-r1"


def test_history_excerpt_is_capped(home, repo, scripted):
    run(home, "Alpha " + "x" * 500)
    run(home, "Beta next")
    entry = home.store.get("worker_runs", key())["history"][0]
    assert "objective_excerpt" not in entry  # run 0 stored only its digest
    run(home, "Gamma " + "y" * 500)
    record = home.store.get("worker_runs", key())
    assert len(record["objective_excerpt"]) == 200 and len(record["history"][1]["objective_excerpt"]) <= 200


def test_run_count_is_capped(home, repo, scripted):
    run(home, "Alpha first step")
    record = home.store.get("worker_runs", key())
    home.store.put("worker_runs", key(), {**record, "run": MAX_RUNS - 1})
    with pytest.raises(PreconditionFailed, match="choose a new task ID"):
        run(home, "Beta builds on alpha")


def test_identical_objective_is_idempotent(home, repo, scripted):
    first = run(home, "Alpha first step")
    again = run(home, "Alpha first step")
    assert again == first and len(scripted[0]) == 1


def test_repeating_an_earlier_objective_is_refused(home, repo, scripted):
    run(home, "Alpha first step")
    run(home, "Beta builds on alpha")
    with pytest.raises(PreconditionFailed) as caught:
        run(home, "Alpha first step")
    assert caught.value.details["repeated_run"] == 0 and caught.value.details["run"] == 1
    assert objectives(scripted) == ["Alpha first step", "Beta builds on alpha"]


@pytest.mark.parametrize("status", ["running", "model_turn", "checking", "unresolved", "stalled"])
def test_continuation_refused_while_previous_run_is_open(home, repo, scripted, status):
    run(home, "Alpha first step")
    record = home.store.get("worker_runs", key())
    home.store.put("worker_runs", key(), {**record, "status": status})
    with pytest.raises(PreconditionFailed) as caught:
        run(home, "Beta builds on alpha")
    assert caught.value.details["run"] == 0 and caught.value.details["run_status"] == status
    assert "run 0" in str(caught.value) and len(scripted[0]) == 1


@pytest.mark.parametrize("mark", [{"published": "abc123"}, {"publishing": True}])
def test_continuation_refused_after_publish_mark(home, repo, scripted, mark):
    run(home, "Alpha first step")
    home.store.put("worktrees", key(), {**home.store.get("worktrees", key()), **mark})
    with pytest.raises(PreconditionFailed, match="published"):
        run(home, "Beta builds on alpha")
    assert len(scripted[0]) == 1


def test_continuation_refused_after_an_r38_style_publish(home, repo, scripted, tmp_path):
    # R38 left no mark: it committed in the worktree and pushed with an upstream.
    root = Path(run(home, "Alpha first step")["worktree"]["path"])
    origin = tmp_path / "origin.git"
    git(tmp_path, "init", "-q", "--bare", str(origin))
    git(root, "add", "--all")
    git(root, "-c", "user.name=fixture", "-c", "user.email=fixture@example.invalid", "commit", "-q", "-m", "pub")
    with pytest.raises(PreconditionFailed, match="published"):  # HEAD moved from the recorded base
        run(home, "Beta builds on alpha")
    git(root, "reset", "-q", "--soft", "HEAD~1")
    git(root, "remote", "add", "origin", str(origin))
    git(root, "push", "-q", "-u", "origin", home.store.get("worktrees", key())["branch"])
    with pytest.raises(PreconditionFailed, match="published"):  # the branch has an upstream
        run(home, "Beta builds on alpha")
    assert len(scripted[0]) == 1


def test_continuation_refused_after_removal(home, repo, scripted):
    first = run(home, "Alpha first step")
    git(repo, "worktree", "remove", "--force", first["worktree"]["path"])
    with pytest.raises(PreconditionFailed, match="removed"):
        run(home, "Beta builds on alpha")
    home.store.path("worktrees", key()).unlink()  # the record is gone too
    with pytest.raises(PreconditionFailed, match="removed"):
        run(home, "Beta builds on alpha")
    assert len(scripted[0]) == 1


def test_crash_in_run_1_model_turn_resumes_run_1(home, repo, scripted):
    run(home, "Alpha first step", _proposal="p-a")
    scripted[1]["crash"] = True
    with pytest.raises(Crash):
        run(home, "Beta builds on alpha", _proposal="p-b")
    record = home.store.get("worker_runs", key())
    assert record["status"] == "model_turn" and record["run"] == 1 and record["turn_id"]
    assert home.store.get("worker_runs", key() + "-r1") is None
    # The Egin checkpoint of run 1 committed its answer before the crash.
    root = Path(home.store.get("worktrees", key())["path"])
    (root / "beta.txt").write_text("Beta builds on alpha\n")
    home.store.put("egin_sessions", key() + "-r1", {"worker_turn_id": record["turn_id"], "status": "done",
                                                     "events": [{"type": "done", "text": "wrote beta.txt"}],
                                                     "turn_event_start": 0, "stats": {}})
    scripted[1]["crash"] = False
    result = run(home, "Beta builds on alpha", _proposal="p-b", _resume=True)
    assert result["summary"] == "wrote beta.txt" and len(scripted[0]) == 2
    done = home.store.get("worker_runs", key())
    assert done["status"] == "completed" and done["run"] == 1 and [r["run"] for r in done["history"]] == [0]


def test_resume_never_continues(home, repo, scripted):
    run(home, "Alpha first step", _proposal="p-a")
    run(home, "Beta builds on alpha", _proposal="p-b")
    with pytest.raises(PreconditionFailed, match="resume never starts a new run"):
        run(home, "Gamma later", _proposal="p-c", _resume=True)
    assert objectives(scripted) == ["Alpha first step", "Beta builds on alpha"]


def approved(home, objective, task_id="fix-1", **extra):
    body = {"action": "code_task", "session": "replay",
            "parameters": {"project": "repo-1", "task_id": task_id, "objective": objective, "write": True, **extra}}
    rec = {"id": "p-" + digest(body)[:32], **body, "fingerprint": digest(body), "status": "pending",
           "created_at": time.time()}
    home.store.put("proposals", rec["id"], rec)
    return rec


def execute(home, rec):
    try:
        Actions(home).execute(rec["id"], "replay", rec["fingerprint"])
    except Exception:  # noqa: BLE001 - the receipt is checked instead
        pass
    return home.store.get("proposals", rec["id"])


def test_open_proposal_blocks_continuation_and_its_resume_never_replays(home, repo, scripted, monkeypatch, binary):
    monkeypatch.setenv("AMAZONIA_MODEL", "ollama-local:fixture")
    p1 = approved(home, "Alpha first step")
    assert execute(home, p1)["status"] == "completed"
    assert home.store.get("worker_runs", key())["proposal"] == p1["id"]
    # P1's effect is uncertain (e.g. a crash after the worker saved its result).
    home.store.put("proposals", p1["id"], {**home.store.get("proposals", p1["id"]), "status": "needs_reconciliation"})
    p2 = approved(home, "Beta builds on alpha")
    saved = execute(home, p2)
    assert saved["status"] == "failed" and p1["id"] in saved["error"] and "Finish it in the terminal" in saved["error"]
    assert objectives(scripted) == ["Alpha first step"]
    # Even if another run now owns the worktree, resuming P1 never runs objective A again.
    run(home, "Beta builds on alpha", _proposal=p2["id"])
    assert code_checkpoint(home.store, home.store.get("proposals", p1["id"])) is None
    with pytest.raises(Blocked, match="No safe coding checkpoint"):
        Actions(home).resume_code(p1["id"], "replay")
    assert objectives(scripted) == ["Alpha first step", "Beta builds on alpha"]


def legacy(home, repo, name):
    """An R38 record set rebound to this repository, with a real worktree at its recorded path."""
    base = git(repo, "rev-parse", "HEAD")
    state = str(home.store.root)

    def bind(value):
        if isinstance(value, dict):
            return {k: bind(v) for k, v in value.items()}
        if isinstance(value, list):
            return [bind(v) for v in value]
        if isinstance(value, str):
            value = value.replace("<BASE>", base)
            if value.startswith("<STATE>"):
                value = str(Path(state, *value[len("<STATE>"):].replace("\\", "/").strip("/").split("/")))
        return value
    rows = bind(R38[name])
    work = rows["worktrees"]
    git(repo, "worktree", "add", "-q", "-b", work["branch"], work["path"], base)
    home.store.put("worktrees", work["id"], work)
    home.store.put("worker_runs", work["id"], rows["worker_runs"])
    return work, rows["worker_runs"]


def test_r38_completed_record_continues(home, repo, scripted):
    assert R38["source"] == "v0.1.0a1-r38"
    work, old = legacy(home, repo, "completed")
    (Path(work["path"]) / "alpha.txt").write_text("Alpha first step\n")
    again = run(home, "Alpha first step")  # identical contract: the R38 result, unchanged
    assert again == old["result"] and not scripted[0]
    run(home, "Beta builds on alpha", _proposal="p-b")
    record = home.store.get("worker_runs", work["id"])
    assert record["run"] == 1 and "alpha.txt" in scripted[0][0][1]
    assert record["history"] == [{"run": 0, "proposal": "", "contract": old["contract"], "status": "completed",
                                  "objective_sha256": old["task"]["objective_sha256"]}]


def test_r38_model_turn_record_resumes(home, repo, scripted):
    work, old = legacy(home, repo, "model_turn")
    old["expires"] = time.time() + 600  # the fixture's walltime has passed; resume needs time left
    home.store.put("worker_runs", work["id"], old)
    assert code_checkpoint(home.store, {"id": "p-any", "parameters": {"project": "repo-1", "task_id": "fix-2"}}) \
        == "model_turn"
    (Path(work["path"]) / "alpha.txt").write_text("Alpha first step\n")
    home.store.put("egin_sessions", work["id"], {"worker_turn_id": old["turn_id"], "status": "done",
                                                 "events": [{"type": "done", "text": "wrote alpha.txt"}],
                                                 "turn_event_start": 0, "stats": {}})
    with pytest.raises(PreconditionFailed, match="resume never starts a new run"):
        run(home, "Beta instead", task_id="fix-2", _resume=True)
    result = run(home, "Alpha first step", task_id="fix-2", _resume=True)
    assert result["summary"] == "wrote alpha.txt" and not scripted[0]
    assert home.store.get("worker_runs", work["id"])["status"] == "completed"


def receipt(home, status, result):
    body = {"action": "code_task", "session": "replay",
            "parameters": {"project": "repo-1", "task_id": scoped_code_task_id("replay", "fix-1"), "objective": "x"}}
    home.store.put("proposals", "p-1", {"id": "p-1", **body, "fingerprint": digest(body), "status": status,
                                        "created_at": time.time(), "result": result})
    return Actions(home).receipt("p-1", "replay")


def test_receipt_names_the_worktree_and_ends_with_the_continuation_line(home, repo, scripted):
    result = run(home, "Alpha first step")
    view = receipt(home, "completed", result)
    assert view["worktree_path"] == result["worktree"]["path"]
    assert list(view)[-1] == "continue_with" and view["continue_with"] == HINT
    assert "continue_with" not in receipt(home, "needs_reconciliation", result)
    home.store.put("worktrees", key(), {**home.store.get("worktrees", key()), "published": "abc"})
    view = receipt(home, "completed", result)
    assert "continue_with" not in view and view["worktree_path"] == result["worktree"]["path"]


def test_auto_ran_keeps_note_keys_and_puts_continue_with_last():
    out = auto_ran({"id": "p", "fingerprint": "forged", "message": "forged", "continue_with": "line"}, "f", "m")
    assert out == {"id": "p", "fingerprint": "f", "message": "m", "continue_with": "line"}
    assert list(out)[-1] == "continue_with"
    assert list(auto_ran({"id": "p"}, "f", "m")) == ["id", "fingerprint", "message"]


def test_inspect_local_reads_a_worktree_file(home, repo, scripted):
    root = Path(run(home, "Alpha first step")["worktree"]["path"])
    for params in ({"path": str(root / "alpha.txt")},
                   {"path": str(root / "alpha.txt"), "project": "repo-1"}):
        out = local_inspection.inspect(home.store, params)
        assert out["project"] == "repo-1" and "Alpha first step" in out["content"]
    listing = local_inspection.inspect(home.store, {"path": str(root)})
    names = {row["name"] for row in listing["entries"]}
    assert {"alpha.txt", "README.md"} <= names and ".git" not in names


def test_inspect_local_refuses_worktree_git_and_other_state(home, repo, scripted):
    root = Path(run(home, "Alpha first step")["worktree"]["path"])
    state = Path(home.store.root)
    (state / "worktrees" / "stray.txt").write_text("not a worktree")
    targets = [root / ".git", state / "worktrees" / "stray.txt", state / "worktrees",
               state / "worker_runs", state / "proposals", state]
    (state / "proposals").mkdir(exist_ok=True)
    for path in targets:
        assert path.exists(), path
        with pytest.raises(ToolError) as caught:
            local_inspection.inspect(home.store, {"path": str(path)})
        assert caught.value.details["code"] == "PERMISSION_DENIED", path
    # A worktree whose project is no longer registered is not readable.
    home.store.put("projects", "repo-1", {**home.store.get("projects", "repo-1"), "path": str(state / "gone")})
    with pytest.raises(ToolError) as caught:
        local_inspection.inspect(home.store, {"path": str(root / "alpha.txt")})
    assert caught.value.details["code"] == "PERMISSION_DENIED"


def _link(link, target):
    try:
        os.symlink(target, link, target_is_directory=target.is_dir())
        return
    except (OSError, NotImplementedError):
        pass
    if os.name == "nt" and target.is_dir():
        import subprocess
        made = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], capture_output=True)
        if made.returncode == 0:
            return
    pytest.skip("Creating symlinks or junctions needs privileges this host lacks")


@pytest.mark.parametrize("where", ["state_file", "state_dir"])
def test_inspect_local_refuses_a_link_from_a_worktree_into_state(home, repo, scripted, where):
    root = Path(run(home, "Alpha first step")["worktree"]["path"])
    state = Path(home.store.root)
    target = state / "worker_runs" if where == "state_dir" else state / "worker_runs" / (key() + ".json")
    link = root / "escape"
    _link(link, target)
    with pytest.raises(ToolError) as caught:
        local_inspection.inspect(home.store, {"path": str(link)})
    assert caught.value.details["code"] == "PERMISSION_DENIED"
    listing = local_inspection.inspect(home.store, {"path": str(root)})
    assert all(row["type"] == "link" for row in listing["entries"] if row["name"] == "escape")


def test_specs_digest_is_unchanged(home):
    assert digest(Capabilities(create_tools(home, Actions(home), "binding")).specs) == HOME_SPECS_SHA256


def test_continued_run_refuses_tests_an_earlier_run_wrote(home, repo, scripted, monkeypatch):
    # The reviewer's probe: run 0 writes tests/test_x.py; run 1 with approved tests must not
    # report checks_passed on a test the model wrote.
    monkeypatch.setattr(worker, "test_runtime_available", lambda store: True)
    ran = []
    monkeypatch.setattr(worker, "approved_test", lambda *a, **k: ran.append(a) or (_ for _ in ()).throw(AssertionError))
    scripted[1]["extra"] = {"tests/test_x.py": "def test_x():\n    assert True\n"}
    run(home, "Alpha first step")
    with pytest.raises(PreconditionFailed) as caught:
        run(home, "Beta builds on alpha", preflight_tests=[["python", "-m", "pytest", "-q", "tests/test_x.py"]])
    assert caught.value.details["run_status"] == "test inputs changed since base"
    assert "tests/test_x.py" in caught.value.details["changed_paths"]
    assert not ran and objectives(scripted) == ["Alpha first step"]
    record = home.store.get("worker_runs", key())
    assert record.get("run", 0) == 0 and record["result"]["verification_status"] != "checks_passed"


def test_repeated_objective_refused_with_other_options(home, repo, scripted, monkeypatch, binary):
    monkeypatch.setenv("AMAZONIA_MODEL", "ollama-local:fixture")
    assert execute(home, approved(home, "Alpha first step"))["status"] == "completed"
    assert execute(home, approved(home, "Beta builds on alpha"))["status"] == "completed"
    again = execute(home, approved(home, "Alpha first step", timeout=300))
    assert again["status"] == "failed" and "already ran this objective" in again["error"]
    assert objectives(scripted) == ["Alpha first step", "Beta builds on alpha"]
    record = home.store.get("worker_runs", key())
    assert record["intent_sha256"] == digest("Beta builds on alpha")
    assert record["history"][0]["intent_sha256"] == digest("Alpha first step")


def test_long_task_label_refused_at_propose_and_unmappable_hint_omitted(home, repo, scripted):
    from amazonia.tool_errors import ArgumentError
    with pytest.raises(ArgumentError) as caught:
        scoped_code_task_id("replay", "a" * 46)
    assert caught.value.details["field"] == "task_id"
    assert scoped_code_task_id("replay", "a" * 45)
    result = run(home, "Alpha first step")
    body = {"action": "code_task", "session": "replay",
            "parameters": {"project": "repo-1", "task_id": "chat-" + "a" * 45 + "-" + "0" * 24, "objective": "x"}}
    home.store.put("proposals", "p-2", {"id": "p-2", **body, "fingerprint": digest(body), "status": "completed",
                                        "created_at": time.time(), "result": result})
    view = Actions(home).receipt("p-2", "replay")
    assert "continue_with" not in view and view["worktree_path"] == result["worktree"]["path"]


def test_missing_worktree_record_refused_before_prepare_for_unfinished_run(home, repo, scripted):
    home.store.put("worker_runs", key(), {"contract": "0" * 64, "status": "running"})
    with pytest.raises(PreconditionFailed) as caught:
        run(home, "Beta builds on alpha")
    assert caught.value.details["run_status"] == "removed"
    assert "Reconcile it in the terminal" in str(caught.value) and "new task_id" in str(caught.value)
    assert not (Path(home.store.root) / "worktrees" / key()).exists() and not scripted[0]


def test_blocked_message_names_the_terminal_reconcile_path(home, repo, scripted):
    run(home, "Alpha first step")
    home.store.put("worker_runs", key(), {**home.store.get("worker_runs", key()), "status": "unresolved"})
    with pytest.raises(PreconditionFailed, match="Reconcile it in the terminal: /resume.*amazonia sessions.*new task_id"):
        run(home, "Beta builds on alpha")


@pytest.mark.parametrize("committed", [False, True])
def test_failed_publish_commit_clears_the_mark_only_when_nothing_was_committed(home, repo, scripted, committed):
    from amazonia import code
    run(home, "Alpha first step")
    rec = home.store.get("worktrees", key())
    root = Path(rec["path"])
    before = git(root, "rev-parse", "HEAD")
    home.store.put("worktrees", key(), {**rec, "publishing": True})
    if committed:  # the commit landed, then the process lost its outcome
        git(root, "add", "--all")
        git(root, "-c", "user.name=f", "-c", "user.email=f@example.invalid", "commit", "-q", "-m", "x")
    code._undo_publishing(home.store, key(), rec, root, before)
    assert bool(home.store.get("worktrees", key()).get("publishing")) is committed
    if not committed:
        assert run(home, "Beta builds on alpha")["worktree"]["id"] == key()
    else:
        with pytest.raises(PreconditionFailed, match="published"):
            run(home, "Beta builds on alpha")


def test_after_a_refused_repeat_a_new_objective_on_the_same_label_runs(home, repo, scripted, monkeypatch, binary):
    monkeypatch.setenv("AMAZONIA_MODEL", "ollama-local:fixture")
    assert execute(home, approved(home, "Alpha first step"))["status"] == "completed"
    assert execute(home, approved(home, "Beta builds on alpha"))["status"] == "completed"
    assert execute(home, approved(home, "Alpha first step", timeout=300))["status"] == "failed"
    # Same objective as the latest run with other options is a repeat too, refused before any effect.
    assert execute(home, approved(home, "Beta builds on alpha", timeout=300))["status"] == "failed"
    gamma = execute(home, approved(home, "Gamma after the refusal"))
    assert gamma["status"] == "completed"
    assert objectives(scripted) == ["Alpha first step", "Beta builds on alpha", "Gamma after the refusal"]
    assert home.store.get("worker_runs", key())["run"] == 2


def test_proposal_refusals_fail_cleanly(home, repo, scripted, monkeypatch, binary):
    monkeypatch.setenv("AMAZONIA_MODEL", "ollama-local:fixture")
    monkeypatch.setattr(worker, "test_runtime_available", lambda store: True)
    scripted[1]["extra"] = {"tests/test_x.py": "def test_x():\n    assert True\n"}
    assert execute(home, approved(home, "Alpha first step"))["status"] == "completed"
    tested = execute(home, approved(home, "Beta with tests", preflight_tests=[["python", "-m", "pytest", "-q"]]))
    assert tested["status"] == "failed" and "test inputs changed since base" in tested["error"]
    home.store.put("worktrees", key(), {**home.store.get("worktrees", key()), "published": "abc"})
    published = execute(home, approved(home, "Beta after publish"))
    assert published["status"] == "failed" and "published" in published["error"]
    assert objectives(scripted) == ["Alpha first step"]


def test_without_a_proposal_the_r38_refusal_stays(home, repo, scripted):
    worker.run_worker(home.store, project="repo-1", task_id="fix-1", objective="Alpha first step", write=True)
    with pytest.raises(PreconditionFailed, match="Existing worker contract differs; choose a new task ID"):
        worker.run_worker(home.store, project="repo-1", task_id="fix-1", objective="Beta", write=True)
    assert objectives(scripted) == ["Alpha first step"]


# --- Round 4: backstop refusals end `failed`; labels never lock on a refusal ---------------

def _backstop_only(monkeypatch):
    """Skip the preflight continuation checks, so run_worker's own backstop decides."""
    from amazonia import worker_continuation
    monkeypatch.setattr(worker_continuation, "preflight", lambda store, p: None)


def _model(monkeypatch):
    monkeypatch.setenv("AMAZONIA_MODEL", "ollama-local:fixture")
    monkeypatch.setattr(worker, "test_runtime_available", lambda store: True)


def _passing_tests(monkeypatch):
    from amazonia.process import Result
    monkeypatch.setattr(worker, "approved_test", lambda store, root, argv, *, timeout, **_: Result(0, "ok", ""))


TESTS = [["python", "-m", "pytest", "-q"]]


@pytest.mark.parametrize("case", ["open", "repeat", "cap", "published", "upstream", "tests", "removed"])
def test_each_backstop_refusal_ends_failed(home, repo, scripted, monkeypatch, binary, tmp_path, case):
    _model(monkeypatch)
    _backstop_only(monkeypatch)
    if case == "tests":
        scripted[1]["extra"] = {"tests/test_x.py": "def test_x():\n    assert True\n"}
    assert execute(home, approved(home, "Alpha first step"))["status"] == "completed"
    objective, extra = "Beta builds on alpha", {}
    record, work = home.store.get("worker_runs", key()), home.store.get("worktrees", key())
    root = Path(work["path"])
    if case == "open":
        home.store.put("worker_runs", key(), {**record, "status": "unresolved"})
    elif case == "repeat":
        assert execute(home, approved(home, "Beta builds on alpha"))["status"] == "completed"
        objective, extra = "Alpha first step", {"timeout": 300}
    elif case == "cap":
        home.store.put("worker_runs", key(), {**record, "run": MAX_RUNS - 1})
    elif case == "published":
        home.store.put("worktrees", key(), {**work, "published": "abc"})
    elif case == "upstream":
        origin = tmp_path / "origin.git"
        git(tmp_path, "init", "-q", "--bare", str(origin))
        git(root, "remote", "add", "origin", str(origin))
        git(root, "push", "-q", "-u", "origin", work["branch"])
    elif case == "tests":
        extra = {"preflight_tests": TESTS}
    elif case == "removed":
        git(repo, "worktree", "remove", "--force", str(root))
    count = len(scripted[0])
    saved = execute(home, approved(home, objective, **extra))
    assert saved["status"] == "failed" and saved["error"].startswith("failed before any effect"), saved["error"]
    assert len(scripted[0]) == count


def test_hand_edited_test_refuses_b_then_c_runs_after_revert(home, repo, scripted, monkeypatch, binary):
    # The reviewer's probe: preflight's stored list misses a later hand edit; the backstop
    # refuses B cleanly, so B does not lock the label, and C runs once the edit is reverted.
    _model(monkeypatch)
    _passing_tests(monkeypatch)
    assert execute(home, approved(home, "Alpha first step"))["status"] == "completed"
    root = Path(home.store.get("worktrees", key())["path"])
    (root / "tests").mkdir()
    (root / "tests" / "test_hand.py").write_text("def test_hand():\n    assert True\n")
    b = execute(home, approved(home, "Beta builds on alpha", preflight_tests=TESTS))
    assert b["status"] == "failed" and "test inputs changed since base" in b["error"]
    assert "tests/test_hand.py" in b["error"]
    (root / "tests" / "test_hand.py").unlink()
    (root / "tests").rmdir()
    c = execute(home, approved(home, "Gamma after revert", preflight_tests=TESTS))
    assert c["status"] == "completed", c.get("error")
    assert c["result"]["verification_status"] == "checks_passed"
    assert objectives(scripted)[-1] == "Gamma after revert"


def test_r38_contract_differs_proposals_do_not_lock_the_label(home, repo, scripted, monkeypatch, binary):
    _model(monkeypatch)
    assert execute(home, approved(home, "Alpha first step"))["status"] == "completed"
    stuck = approved(home, "Older R38 objective")
    home.store.put("proposals", stuck["id"], {**stuck, "status": "needs_reconciliation", "started_at": time.time(),
                                              "error": "Existing worker contract differs; choose a new task ID"})
    assert code_checkpoint(home.store, home.store.get("proposals", stuck["id"])) is None
    assert execute(home, approved(home, "Beta builds on alpha"))["status"] == "completed"


def test_stuck_unresumable_proposal_does_not_lock_but_its_run_still_refuses(home, repo, scripted, monkeypatch, binary):
    _model(monkeypatch)
    p1 = execute(home, approved(home, "Alpha first step"))
    home.store.put("proposals", p1["id"], {**p1, "status": "needs_reconciliation"})
    home.store.put("worker_runs", key(), {**home.store.get("worker_runs", key()), "status": "unresolved"})
    saved = execute(home, approved(home, "Beta builds on alpha"))
    assert saved["status"] == "failed" and "Reconcile it in the terminal" in saved["error"]
    assert "use a new task_id" in saved["error"]


def test_preflight_repeat_needs_the_same_model(home, repo, scripted, monkeypatch, binary):
    _model(monkeypatch)
    first = execute(home, approved(home, "Alpha first step"))
    assert first["status"] == "completed"

    def clone(pid):
        rec = {"id": pid, "action": "code_task", "session": "replay", "parameters": dict(first["parameters"]),
               "status": "pending", "created_at": time.time()}
        rec["fingerprint"] = digest({k: rec[k] for k in ("action", "parameters", "session")})
        home.store.put("proposals", pid, rec)
        return rec
    # Same parameters and the same resolved model: run_worker returns the earlier result.
    same = execute(home, clone("p-same"))
    assert same["status"] == "completed" and same["result"] == first["result"]
    # Same parameters, another resolved model: a repeat, refused before any effect.
    monkeypatch.setenv("AMAZONIA_MODEL", "ollama-local:other")
    saved = execute(home, clone("p-other-model"))
    assert saved["status"] == "failed" and "already ran this objective" in saved["error"]
    assert objectives(scripted) == ["Alpha first step"]


def test_reverted_test_change_lets_the_continuation_run(home, repo, scripted, monkeypatch, binary):
    # Preflight never refuses on remembered paths: run 0 wrote tests/test_x.py, the owner deleted
    # it, and B with approved tests completes, judged on live Git under the lock.
    _model(monkeypatch)
    _passing_tests(monkeypatch)
    scripted[1]["extra"] = {"tests/test_x.py": "def test_x():\n    assert True\n"}
    assert execute(home, approved(home, "Alpha first step"))["status"] == "completed"
    root = Path(home.store.get("worktrees", key())["path"])
    (root / "tests" / "test_x.py").unlink()
    (root / "tests").rmdir()
    b = execute(home, approved(home, "Beta builds on alpha", preflight_tests=TESTS))
    assert b["status"] == "completed", b.get("error")
    assert b["result"]["verification_status"] == "checks_passed"


def _base_with_tests(home, repo):
    (repo / "tests").mkdir()
    (repo / "tests" / "test_hard.py").write_text("def test_hard():\n    assert 1 + 1 == 2\n" + "# pad\n" * 20)
    git(repo, "add", "-A")
    git(repo, "-c", "user.name=f", "-c", "user.email=f@example.invalid", "commit", "-q", "-m", "tests")


@pytest.mark.parametrize("change", ["staged_rename", "staged_delete"])
def test_staged_move_or_delete_of_a_test_is_refused_cleanly(home, repo, scripted, monkeypatch, binary, change):
    from amazonia.worker_continuation import _changed_since_base
    _model(monkeypatch)
    _passing_tests(monkeypatch)
    _base_with_tests(home, repo)
    assert execute(home, approved(home, "Alpha first step"))["status"] == "completed"
    work = home.store.get("worktrees", key())
    root = Path(work["path"])
    assert (root / "tests" / "test_hard.py").exists()
    if change == "staged_rename":  # what run 0 did; preview_worktree then staged it
        (root / "src").mkdir()
        (root / "tests" / "test_hard.py").rename(root / "src" / "notes.py")
    else:
        (root / "tests" / "test_hard.py").unlink()
    git(root, "add", "--all")
    assert "tests/test_hard.py" in _changed_since_base(root, work["base"])
    b = execute(home, approved(home, "Beta builds on alpha", preflight_tests=TESTS))
    assert b["status"] == "failed" and "test inputs changed since base" in b["error"]
    assert "tests/test_hard.py" in b["error"] and "revert" in b["error"]
    assert objectives(scripted) == ["Alpha first step"]


def test_a_write_inside_reads_raises():
    from amazonia import effects, storage
    from amazonia.storage import ReadOnlyViolation
    with effects.effect_ledger() as ledger:
        with pytest.raises(ReadOnlyViolation):
            with effects.reads():
                storage.mark_effect("write")
        with pytest.raises(ReadOnlyViolation):
            with effects.reads():
                storage.mark_effect("process")
        with effects.reads():
            storage.mark_effect("git-read")
        assert ledger.effects == 0 and ledger.reading is False


def test_store_put_and_plain_process_inside_reads_raise(home, tmp_path):
    from amazonia import effects
    from amazonia.process import read_git, run as run_process
    from amazonia.storage import ReadOnlyViolation
    with effects.effect_ledger() as ledger:
        with effects.reads():
            with pytest.raises(ReadOnlyViolation):
                home.store.put("probe", "k", {"v": 1})
            with pytest.raises(ReadOnlyViolation):
                run_process(["git", "--version"])
            assert read_git(tmp_path, "--version").startswith("git version")
        assert ledger.effects == 0
    assert home.store.get("probe", "k") is None


def test_crashed_executing_proposal_without_checkpoint_does_not_lock(home, repo, scripted, monkeypatch, binary):
    _model(monkeypatch)
    p1 = execute(home, approved(home, "Alpha first step"))
    home.store.put("proposals", p1["id"], {**p1, "status": "executing", "started_at": time.time()})
    assert code_checkpoint(home.store, home.store.get("proposals", p1["id"])) == "completed"
    # With a resumable checkpoint an executing proposal still blocks the label.
    blocked = execute(home, approved(home, "Beta builds on alpha"))
    assert blocked["status"] == "failed" and "is executing" in blocked["error"]
    # Crashed: its worker run is unresolved, so there is nothing to resume; no label lock, and
    # the run's own status still refuses the continuation with the terminal steps.
    home.store.put("worker_runs", key(), {**home.store.get("worker_runs", key()), "status": "unresolved"})
    assert code_checkpoint(home.store, home.store.get("proposals", p1["id"])) is None
    saved = execute(home, approved(home, "Gamma later"))
    assert saved["status"] == "failed" and "is executing" not in saved["error"]
    assert "Reconcile it in the terminal" in saved["error"]


def test_refusal_receipt_carries_a_structured_marker(home, repo, scripted, monkeypatch, binary):
    _model(monkeypatch)
    _backstop_only(monkeypatch)
    assert execute(home, approved(home, "Alpha first step"))["status"] == "completed"
    home.store.put("worktrees", key(), {**home.store.get("worktrees", key()), "published": "abc"})
    saved = execute(home, approved(home, "Beta builds on alpha"))
    assert saved["status"] == "failed" and saved["verification"]["refusal"] == "code_task_continuation"
    assert code_checkpoint(home.store, {**saved, "status": "needs_reconciliation", "error": "other text"}) is None


def test_conflict_after_an_effect_still_reconciles(home, repo, scripted, monkeypatch, binary):
    # still_continuing's "changed while waiting" path: the worktree changed after prepare_worktree
    # (an effect was marked), so the refusal is not a no-effect failure.
    _model(monkeypatch)
    assert execute(home, approved(home, "Alpha first step"))["status"] == "completed"
    real = worker.prepare_worktree

    def racing(store, project, task_id):
        work = real(store, project, task_id)
        store.put("worktrees", work["id"], {**work, "publishing": True})  # a publication slipped in
        return work
    monkeypatch.setattr(worker, "prepare_worktree", racing)
    saved = execute(home, approved(home, "Beta builds on alpha"))
    assert saved["status"] == "needs_reconciliation" and "changed while this run waited" in saved["error"]
    assert objectives(scripted) == ["Alpha first step"]


def test_git_read_blocked_during_the_continuation_check_fails_cleanly(home, repo, scripted, monkeypatch, binary):
    # E.g. `ls-files --others` over a huge ignored .venv exceeds the output limit: still reads only.
    import amazonia.worker_continuation as wc
    from amazonia.storage import Blocked
    _model(monkeypatch)
    assert execute(home, approved(home, "Alpha first step"))["status"] == "completed"

    def too_big(*_args, **_kwargs):
        raise Blocked("Command output exceeded limit")
    monkeypatch.setattr(wc, "read_git", too_big)
    _backstop_only(monkeypatch)
    b = execute(home, approved(home, "Beta builds on alpha", preflight_tests=TESTS))
    assert b["status"] == "failed" and b["error"].startswith("failed before any effect"), b["error"]
    assert "output exceeded limit" in b["error"] and "new task_id" in b["error"]
    assert objectives(scripted) == ["Alpha first step"]
