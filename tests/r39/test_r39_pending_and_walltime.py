"""A4: the post-turn pending list is capped. A8: /resume refuses a run whose walltime is used up."""
import time

import pytest

from amazonia import project_worker
from amazonia.actions import Actions
from amazonia.chat_commands import _command
from amazonia.chat_display import _display_proposals
from amazonia.chat_terminal import ChatTerminal
from amazonia.home import Home
from amazonia.storage import Blocked, digest

SESSION = "s-wall"
CHECKPOINT = "chat-wall-checkpoint"
CODE = {"project": "repo-1", "task_id": "fix-1", "objective": "Fix the clamp", "write": True, "timeout": 900}


class Agent:
    selection = "ollama-local:gemma3:4b"

    def turn(self, *args, **kwargs):
        raise AssertionError("no model turn")


@pytest.fixture
def home(tmp_path):
    home = Home(tmp_path / "state", tmp_path / "vault")
    home.store.put("interactive_sessions", SESSION,
                   {"session": SESSION, "egin_id": CHECKPOINT, "model": Agent.selection, "opens": 1})
    return home


# --- A4 ------------------------------------------------------------------------------

def _pending(home, count):
    actions = Actions(home)
    made = []
    for index in range(count):
        rec = actions.propose("remember", {"project": "coffee", "text": f"note {index}"}, SESSION)
        rec["created_at"] = time.time() - 1000 + index
        home.store.put("proposals", rec["id"], rec)
        made.append(rec)
    return made


def _shown(home, capsys, **kwargs):
    _display_proposals(ChatTerminal(plain=True), Actions(home).pending(SESSION), **kwargs)
    return capsys.readouterr().out


def test_many_pending_show_the_count_the_newest_three_and_a_pointer(home, capsys):
    made = _pending(home, 25)
    out = _shown(home, capsys, limit=3)
    assert "25 waiting" in out
    for rec in made[-3:]:
        assert rec["id"][:12] in out
    for rec in made[:-3]:
        assert rec["id"] not in out
    assert "22 older not shown" in out and "Type pending to list all" in out
    out.encode("cp1252")  # ASCII-safe on a Windows console


def test_at_most_three_pending_show_all_without_a_pointer(home, capsys):
    made = _pending(home, 3)
    out = _shown(home, capsys, limit=3)
    assert all(rec["id"][:12] in out for rec in made)
    assert "Type pending" not in out and "waiting" not in out


def test_the_pending_command_still_lists_every_proposal(home, capsys):
    from amazonia.chat_approvals import _review_input
    made = _pending(home, 25)
    assert _review_input("pending", home, SESSION, Agent(), Actions(home), ChatTerminal(plain=True))
    out = capsys.readouterr().out
    assert all(rec["id"][:12] in out for rec in made) and "Type pending" not in out


# --- A8 ------------------------------------------------------------------------------

def _run(home, *, expires, status="ready_to_verify", parameters=CODE):
    body = {"action": "code_task", "parameters": parameters, "session": SESSION}
    rec = {"id": "p-" + digest(body)[:32], **body, "fingerprint": digest(body), "status": "needs_reconciliation",
           "created_at": time.time() - 5000, "started_at": time.time() - 4000}
    home.store.put("proposals", rec["id"], rec)
    work = "w-" + digest([parameters["project"], parameters["task_id"]])[:40]
    worker = {"status": status}
    if expires is not None:
        worker["expires"] = expires
    home.store.put("worker_runs", work, worker)
    return rec["id"], work


def _resume(home, key):
    return _command(f"/resume {key}", home, SESSION, CHECKPOINT, ChatTerminal(plain=True), Actions(home), Agent())


@pytest.fixture
def started(monkeypatch):
    calls = []
    monkeypatch.setattr(Actions, "_finish", lambda self, rec, *, fresh=False: calls.append(rec["id"]) or {"ok": 1})
    monkeypatch.setattr(project_worker, "run_code_task", lambda *a, **k: calls.append("worker"), raising=False)
    return calls


def test_resume_of_an_exhausted_walltime_says_so_and_starts_nothing(home, started):
    key, work = _run(home, expires=time.time() - 30)
    before = (home.store.get("proposals", key), home.store.get("worker_runs", work))
    with pytest.raises(Blocked) as refused:
        _resume(home, key)
    text = str(refused.value)
    assert "used all of its approved walltime (900 s)" in text and "cannot continue" in text
    assert f"amazonia code-task accept|abandon {key}" in text
    assert started == []
    assert (home.store.get("proposals", key), home.store.get("worker_runs", work)) == before
    assert home.store.get("proposals", key)["parameters"]["timeout"] == 900


def test_resume_with_walltime_left_still_resumes(home, started):
    key, _ = _run(home, expires=time.time() + 300)
    assert _resume(home, key) and started == [key]


@pytest.mark.parametrize("status", ["checking", "model_turn"])
def test_checking_and_model_turn_runs_keep_their_own_resume_after_the_walltime(home, started, status):
    key, _ = _run(home, expires=time.time() - 30, status=status)
    assert _resume(home, key) and started == [key]


def test_the_selector_does_not_offer_an_exhausted_run(home, started):
    from amazonia.chat_resume import candidates, survey
    key, _ = _run(home, expires=time.time() - 30)
    assert not [row for row in candidates(home.store, SESSION, CHECKPOINT) if row["id"] == key]
    attention = survey(home.store, SESSION, CHECKPOINT)[1]
    assert any(row["id"] == key and "approved walltime" in row["state"] and "code-task accept|abandon" in row["state"]
               for row in attention)
