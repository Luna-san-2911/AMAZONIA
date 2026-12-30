"""A worker run that spends its Egin turn budget settles its task instead of stranding its task_id.

Offline: a real Git worktree and the real EginSession with a fake step runner and a placeholder
binary (no model, no network). The stored state matches the live records of p-03c6cad2 and
p-4d6278d7: proposal needs_reconciliation, worker record model_turn, checkpoint running with
remaining 0.
"""
from __future__ import annotations

import contextlib
import json
import os
import re
import sys
import time
from pathlib import Path

import pytest

from amazonia import chat_resume, cli, egin_runtime, project_worker as worker
from amazonia.action_dispatch import ACTIONS
from amazonia.actions import Actions
from amazonia.chat_resume import survey
from amazonia.core_tools import create_tools
from amazonia.egin_bridge import Capabilities
from amazonia.git_worktrees import git, register_project, work_lock
from amazonia.process import Result
from amazonia.resume_rules import code_checkpoint
from amazonia.storage import Blocked, Store, digest
from amazonia.worker_settle import settle
from r38.conftest import binary  # noqa: F401 - placeholder Egin binary fixture

from .test_r39_continuation import HOME_SPECS_SHA256, approved, execute, key, legacy

SLICE = 30  # the default worker step budget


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
def steps(monkeypatch, binary):
    """The real EginSession; each fake step stays `running` until control["finish"] is set."""
    control = {"finish": False, "calls": 0}

    def runner(argv, **kwargs):
        payload = json.loads(kwargs["data"])
        control["calls"] += 1
        done = control["finish"]
        result = {"status": "done" if done else "running", "stats": {},
                  "events": [{"type": "done", "text": "finished"}] if done else [],
                  "messages": payload.get("messages") or [{"role": "user", "content": "work"}]}
        return Result(0, json.dumps({"result": result}), "")

    class Session(egin_runtime.EginSession):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs, runner=runner)

    monkeypatch.setenv("AMAZONIA_MODEL", "ollama-local:fixture")
    monkeypatch.setattr(worker, "EginSession", Session)
    monkeypatch.setattr(worker, "approved_default", lambda root, model: "ollama-local:fixture")
    monkeypatch.setattr(worker, "verified_binary", lambda store: None)
    return control


def checkpoint(home, run=0):
    return home.store.get("egin_sessions", key() + (f"-r{run}" if run else ""))


def stuck(home, steps, objective="Alpha first step", **extra):
    """A code_task whose worker spent its whole step budget: the logged failure."""
    saved = execute(home, approved(home, objective, **extra))
    assert saved["status"] == "needs_reconciliation" and "turn budget exhausted" in saved["error"]
    assert home.store.get("worker_runs", key())["status"] == "model_turn"
    assert checkpoint(home)["status"] == "running" and checkpoint(home)["remaining"] == 0
    return saved


def test_continuation_of_a_stuck_run_is_refused_and_names_both_ways_out(home, repo, steps):
    first = stuck(home, steps)
    second = execute(home, approved(home, "Beta builds on alpha"))
    assert second["status"] == "failed" and first["id"] in second["error"]
    assert "/resume " + first["id"] in second["error"]
    assert "amazonia code-task accept|abandon " + first["id"] in second["error"]


def test_resume_grants_one_bounded_slice_each_time(home, repo, steps):
    first = stuck(home, steps)
    assert steps["calls"] == SLICE
    for used in (2, 3):
        with pytest.raises(Blocked, match="turn budget exhausted"):
            Actions(home).resume_code(first["id"], "replay")
        assert steps["calls"] == used * SLICE  # one fresh slice, never more
        assert checkpoint(home)["remaining"] == 0
        assert code_checkpoint(home.store, home.store.get("proposals", first["id"])) == "model_turn"
    steps["finish"] = True
    Actions(home).resume_code(first["id"], "replay")
    assert steps["calls"] == 3 * SLICE + 1
    assert home.store.get("proposals", first["id"])["status"] == "completed"
    assert home.store.get("worker_runs", key())["status"] == "completed"


def test_resume_after_the_walltime_lapsed_gets_bounded_walltime(home, repo, steps):
    first = stuck(home, steps, timeout=120)
    home.store.put("worker_runs", key(), {**home.store.get("worker_runs", key()), "expires": time.time() - 5})
    home.store.put("egin_sessions", key(), {**checkpoint(home), "expires": time.time() - 5})
    with pytest.raises(Blocked, match="turn budget exhausted"):
        Actions(home).resume_code(first["id"], "replay")
    assert steps["calls"] == 2 * SLICE
    assert time.time() < home.store.get("worker_runs", key())["expires"] <= time.time() + 120


def test_a_fresh_dispatch_never_renews_a_spent_checkpoint(home, repo, steps):
    stuck(home, steps)
    with pytest.raises(Blocked, match="turn budget exhausted"):  # no _resume: the owner did not ask
        worker.run_worker(home.store, project="repo-1", task_id="fix-1", write=True,
                          objective="Alpha first step\n\nSelected guidance (advisory, not authorization):\n")
    assert steps["calls"] == SLICE


def test_chat_resume_says_how_to_stop_a_run_that_is_still_stuck(home, repo, steps):
    first = stuck(home, steps)
    lines = []

    class Terminal:
        def line(self, text, **_):
            lines.append(text)

        def activity(self, _):
            return contextlib.nullcontext()

    with pytest.raises(Blocked, match="turn budget exhausted"):
        chat_resume.command("/resume " + first["id"], home, "replay", None, Terminal(), Actions(home), None)
    assert any("amazonia code-task accept|abandon " + first["id"] in line for line in lines)
    attention = survey(home.store, "replay")
    assert first["id"] in [row["id"] for row in attention[0]]  # still resumable


def test_accept_completes_the_run_so_the_task_continues(home, repo, steps):
    first = stuck(home, steps)
    root = Path(home.store.get("worktrees", key())["path"])
    (root / "partial.txt").write_text("kept\n")
    view = settle(home.store, first["id"], "accept")
    assert view["decision"] == "accept" and view["worktree_path"] == str(root)
    record = home.store.get("worker_runs", key())
    assert record["status"] == "completed" and record["result"]["verification_status"] == "owner_accepted"
    assert "partial.txt" in record["result"]["status"]
    # An accepted run reports its changes like a finished one, untracked files included.
    assert "partial.txt" in record["result"]["diff_stat"]
    assert [row["path"] for row in record["result"]["changes"]["files"]] == ["partial.txt"]
    saved = home.store.get("proposals", first["id"])
    assert saved["status"] == "completed" and "error" not in saved
    assert saved["verification"]["status"] == "unverified" and saved["settlement"]["decision"] == "accept"
    assert Actions(home).receipt(first["id"], "replay")["status"] == "completed"
    steps["finish"] = True
    second = execute(home, approved(home, "Beta builds on alpha"))
    assert second["status"] == "completed", second.get("error")
    assert second["result"]["worktree"]["path"] == str(root) and (root / "partial.txt").exists()
    assert home.store.get("worker_runs", key())["history"][0]["proposal"] == first["id"]


def test_abandon_fails_the_run_and_keeps_the_worktree(home, repo, steps):
    first = stuck(home, steps)
    root = Path(home.store.get("worktrees", key())["path"])
    (root / "partial.txt").write_text("kept\n")
    settle(home.store, first["id"], "abandon")
    assert (root / "partial.txt").read_text() == "kept\n" and home.store.get("worktrees", key())
    assert home.store.get("worker_runs", key())["status"] == "failed"
    saved = home.store.get("proposals", first["id"])
    assert saved["status"] == "failed" and "abandoned" in saved["error"].lower()
    assert not saved["error"].startswith("failed before any effect")
    with pytest.raises(Blocked):
        Actions(home).resume_code(first["id"], "replay")
    calls = steps["calls"]
    for objective in ("Beta builds on alpha", "Alpha first step"):
        refused = execute(home, approved(home, objective, timeout=300))
        assert refused["status"] == "failed" and "abandoned" in refused["error"], refused["error"]
        assert "new task_id" in refused["error"]
    repeat = execute(home, approved(home, "Alpha first step"))
    assert repeat["status"] == "failed" and "abandoned" in repeat["error"]
    assert steps["calls"] == calls
    assert not [row for row in survey(home.store, "replay")[1] if row["id"] == first["id"]]


def test_settle_handles_a_continued_run(home, repo, steps):
    steps["finish"] = True
    assert execute(home, approved(home, "Alpha first step"))["status"] == "completed"
    steps["finish"] = False
    second = execute(home, approved(home, "Beta builds on alpha"))
    assert second["status"] == "needs_reconciliation" and checkpoint(home, 1)["remaining"] == 0
    settle(home.store, second["id"], "accept")
    record = home.store.get("worker_runs", key())
    assert record["run"] == 1 and record["status"] == "completed" and record["history"][0]["run"] == 0


def test_settle_takes_an_unresolved_run_with_no_safe_checkpoint(home, repo, steps):
    first = stuck(home, steps)
    home.store.put("worker_runs", key(), {**home.store.get("worker_runs", key()), "status": "unresolved"})
    assert code_checkpoint(home.store, home.store.get("proposals", first["id"])) is None
    settle(home.store, first["id"], "accept")
    assert home.store.get("worker_runs", key())["status"] == "completed"


def test_settle_after_a_resume_refused_because_the_contract_changed(home, repo, steps, monkeypatch):
    first = stuck(home, steps)
    monkeypatch.setattr(worker, "approved_default", lambda root, model: "ollama-local:other")
    with pytest.raises(Blocked, match="contract differs"):
        Actions(home).resume_code(first["id"], "replay")
    settle(home.store, first["id"], "accept")
    assert home.store.get("worker_runs", key())["status"] == "completed"


def test_settle_an_r38_model_turn_record(home, repo, steps):
    work, old = legacy(home, repo, "model_turn")
    rec = approved(home, "Alpha first step", task_id="fix-2")
    home.store.put("proposals", rec["id"], {**rec, "status": "needs_reconciliation", "started_at": time.time()})
    settle(home.store, rec["id"], "accept")
    record = home.store.get("worker_runs", work["id"])
    assert record["status"] == "completed" and record["contract"] == old["contract"]


def test_settle_refuses_what_it_should_not_touch(home, repo, steps):
    first = stuck(home, steps)
    with pytest.raises(Blocked, match="accept or abandon"):
        settle(home.store, first["id"], "retry")
    with pytest.raises(Blocked, match="Unknown proposal"):
        settle(home.store, "p-missing", "accept")
    with work_lock(home.store, "worktree-" + digest(key())[:24]):  # a worker still holds the worktree
        with pytest.raises(Blocked, match="busy"):
            settle(home.store, first["id"], "accept")
    other = execute(home, approved(home, "Beta builds on alpha"))  # failed: nothing to settle
    with pytest.raises(Blocked, match="Only an executing or needs_reconciliation"):
        settle(home.store, other["id"], "abandon")
    home.store.put("proposals", other["id"], {**other, "status": "needs_reconciliation"})
    with pytest.raises(Blocked, match="no worker run of its own"):
        settle(home.store, other["id"], "abandon")
    assert home.store.get("worker_runs", key())["status"] == "model_turn"
    home.store.put("proposals", first["id"], {**home.store.get("proposals", first["id"]), "session": "forged"})
    with pytest.raises(Blocked, match="changed"):
        settle(home.store, first["id"], "accept")


def run_cli(monkeypatch, home, operation, proposal, *, tty, answer):
    asked = []
    monkeypatch.setattr(sys.stdin, "isatty", lambda: tty, raising=False)

    def reply(prompt=""):
        asked.append(prompt)
        if isinstance(answer, BaseException):
            raise answer
        return answer

    monkeypatch.setattr("builtins.input", reply)
    monkeypatch.setattr(sys, "argv", ["amazonia", "code-task", operation, proposal, "--state", str(home.store.root)])
    return cli.main(), asked


@pytest.mark.parametrize("tty,answer", [(False, "y"), (True, ""), (True, "n"), (True, EOFError())])
def test_cli_settles_nothing_without_a_terminal_and_a_yes(home, repo, steps, monkeypatch, capsys, tty, answer):
    first = stuck(home, steps)
    code, asked = run_cli(monkeypatch, home, "accept", first["id"], tty=tty, answer=answer)
    assert code == 1 and len(asked) == (1 if tty else 0)
    assert home.store.get("proposals", first["id"])["status"] == "needs_reconciliation"
    assert home.store.get("worker_runs", key())["status"] == "model_turn"


def test_cli_accept_after_y(home, repo, steps, monkeypatch, capsys):
    first = stuck(home, steps)
    code, asked = run_cli(monkeypatch, home, "accept", first["id"], tty=True, answer="y")
    shown = capsys.readouterr().out
    assert code == 0 and "[y/N]" in asked[0] and home.store.get("worktrees", key())["path"] in shown
    assert home.store.get("proposals", first["id"])["status"] == "completed"


def test_no_model_surface_can_settle(home, repo, steps):
    specs = Capabilities(create_tools(home, Actions(home), "binding")).specs
    assert digest(specs) == HOME_SPECS_SHA256
    text = json.dumps(specs).lower()
    assert "code-task" not in text and "settle" not in text and "abandon" not in text
    assert not [name for name in ACTIONS if "settle" in name or "abandon" in name]
    source = Path(worker.__file__).parent
    imports = re.compile(r"^\s*(from \S+ import .*worker_settle|from \.worker_settle |import .*worker_settle)", re.M)
    importers = {path.name for path in source.rglob("*.py") if imports.search(path.read_text(encoding="utf-8"))}
    assert importers == {"cli.py", "cli_internal.py"}


def test_real_egin_resumes_a_spent_worker_turn(home, repo, monkeypatch, mock_provider):
    """The same path through the installed binary and a loopback model."""
    source = os.environ.get("AMAZONIA_EGIN_TEST_STATE")
    if not source:
        pytest.skip("Set AMAZONIA_EGIN_TEST_STATE to the installed Egin state directory")
    binary, sha = egin_runtime.verified_binary(Store(Path(source)))
    monkeypatch.setenv("AMAZONIA_EGIN_BIN", str(binary))
    monkeypatch.setenv("AMAZONIA_EGIN_SHA256", sha)
    monkeypatch.setenv("AMAZONIA_MODEL", "ollama-local:test")
    settings, env = egin_runtime.model_settings("ollama-local:test")
    settings["base_url"] = mock_provider.url + "/v1"
    monkeypatch.setattr(egin_runtime, "model_settings", lambda selection: (dict(settings), env))
    monkeypatch.setattr(worker, "approved_default", lambda root, model: "ollama-local:test")
    monkeypatch.setattr(worker, "verified_binary", lambda store: None)

    class Short(egin_runtime.EginSession):
        autonomous_steps = 2  # the worker's step budget, kept small

    monkeypatch.setattr(worker, "EginSession", Short)
    listing = ("amazonia__list_code", {})
    mock_provider.replies.extend([listing, listing])
    first = execute(home, approved(home, "Alpha first step"))
    assert first["status"] == "needs_reconciliation" and "turn budget exhausted" in first["error"]
    mock_provider.replies.extend([listing, "finished"])
    Actions(home).resume_code(first["id"], "replay")
    assert len(mock_provider.requests) == 4
    record = home.store.get("worker_runs", key())
    assert record["status"] == "completed" and record["result"]["summary"] == "finished"
