"""one /resume picks the right kind; the old commands stay as aliases.

The selector reads the store with the exact predicates of the functions that resume.
Nothing changes before the operator chooses, nothing the underlying function would refuse
is offered, and an uncertain effect is never retried. Offline: no SSH, network or model.
"""
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

from amazonia.actions import Actions
from amazonia.chat_commands import _command
from amazonia.chat_terminal import ChatTerminal
from amazonia.home import Home
from amazonia.ssh_sessions import SSHCheckFailed
from amazonia.storage import Blocked, digest

LOCAL = "ollama-local:gemma3:4b"
SESSION = "s-resume"
CHECKPOINT = "chat-resume-checkpoint"
STEP = "a" * 32
CODE = {"project": "repo-1", "task_id": "fix-1", "objective": "Fix the clamp", "write": True}
INVESTIGATION = {"project": "repo-1", "batch_id": "batch-1", "tasks": []}


class TTY:
    def isatty(self):
        return True


class Agent:
    selection = LOCAL

    def __init__(self):
        self.calls = []

    def turn(self, message, **kwargs):
        self.calls.append((message, kwargs.get("renew_exhausted")))
        return {"text": "turn resumed", "turn_events": []}


@pytest.fixture
def home(tmp_path, monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("/resume must not open a network connection or process")

    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(urllib.request, "urlopen", refuse)
    monkeypatch.setattr(subprocess, "run", refuse)
    monkeypatch.setattr(subprocess, "Popen", refuse)
    monkeypatch.setattr("builtins.input", lambda prompt="": pytest.fail("unexpected prompt"))
    home = Home(tmp_path / "state", tmp_path / "vault")
    home.store.put("interactive_sessions", SESSION,
                   {"session": SESSION, "egin_id": CHECKPOINT, "model": LOCAL, "opens": 1})
    ssh = []

    def connect(alias):
        ssh.append(alias)
        raise SSHCheckFailed("tcp", "connection_timeout", "fixture failed")

    monkeypatch.setattr(home.ssh_sessions, "connect", connect)
    home.ssh_attempts = ssh
    yield home
    home.ssh_sessions.close()


@pytest.fixture
def finished(monkeypatch):
    """The effect phase of a resume; the real resume_code/resume_investigation checks still run."""
    done = []

    def finish(self, rec, *, fresh=False):
        done.append(rec["id"])
        return {"resumed": rec["id"]}

    monkeypatch.setattr(Actions, "_finish", finish)
    return done


def tty(monkeypatch, *answers):
    monkeypatch.setattr(sys, "stdin", TTY())
    asked = []
    replies = iter(answers)

    def answer(prompt=""):
        asked.append(prompt)
        return next(replies)

    monkeypatch.setattr("builtins.input", answer)
    return asked


def run(home, capsys, user, agent=None):
    agent = agent or Agent()
    handled = _command(user, home, SESSION, CHECKPOINT, ChatTerminal(plain=True), Actions(home), agent)
    return handled, capsys.readouterr().out, agent


def snapshot(home):
    root = Path(home.store.root)
    return {str(path.relative_to(root)): path.read_bytes() for path in root.rglob("*") if path.is_file()}


def ssh_check(home, status="blocked"):
    home.store.put("ssh_verification", SESSION, {
        "alias": "fixture", "profile_binding": None, "status": status, "stage": "tcp",
        "reason": "connection_timeout", "attempts": 1, "history": [], "hosts": [],
        "last_verified_stage": None, "observed_at": time.time() - 7200})


def turn(home, **state):
    home.store.put("egin_sessions", CHECKPOINT, {"status": "running", **state})


def proposal(home, action, parameters, *, status, session=SESSION, started=True, **extra):
    body = {"action": action, "parameters": parameters, "session": session}
    record = {"id": "p-" + digest(body)[:32], **body, "fingerprint": digest(body),
              "status": status, "created_at": time.time() - 90000, **extra}
    if started:
        record["started_at"] = time.time() - 86400
    home.store.put("proposals", record["id"], record)
    return record["id"]


def code_task(home, *, status="needs_reconciliation", checkpoint="ready_to_verify", task_id="fix-1"):
    key = proposal(home, "code_task", {**CODE, "task_id": task_id}, status=status)
    if checkpoint:
        home.store.put("worker_runs", "w-" + digest(["repo-1", task_id])[:40], {"status": checkpoint})
    return key


def investigation(home, *, status="executing", **extra):
    return proposal(home, "investigate_code", INVESTIGATION, status=status, **extra)


# --- One candidate: show it in one line and run it ---------------------------------

def test_a_single_ssh_check_is_resumed(home, capsys):
    ssh_check(home)
    handled, shown, agent = run(home, capsys, "/resume")
    assert handled and home.ssh_attempts == ["fixture"] and agent.calls == []
    assert "Resuming SSH check fixture (blocked" in shown and "2h ago" in shown
    assert home.store.get("ssh_verification", SESSION)["attempts"] == 2


@pytest.mark.parametrize("state, intent", [
    ({}, None),
    ({"inflight": True, "local_inflight_step": STEP}, {"step": "b" * 32}),
], ids=["unfinished", "interrupted-before-effect"])
def test_a_single_model_turn_is_resumed(home, capsys, state, intent):
    turn(home, **state)
    if intent:
        home.store.put("egin_effect_intents", CHECKPOINT, intent)
    handled, shown, agent = run(home, capsys, "/resume")
    assert handled and agent.calls == [(None, True)] and home.ssh_attempts == []
    assert f"Resuming model turn {CHECKPOINT}" in shown and "turn resumed" in shown


# An approved proposal never runs from a bare /resume without the operator naming it:
# /resume <id>, or y at a terminal prompt that names the ID. Never without a terminal.

@pytest.mark.parametrize("make, label", [
    (lambda home: code_task(home), "coding task"),
    (lambda home: investigation(home, status="needs_reconciliation"), "investigation"),
], ids=["code", "investigation"])
def test_a_single_proposal_is_not_run_without_a_terminal(home, capsys, finished, make, label):
    key = make(home)
    before = snapshot(home)
    handled, shown, agent = run(home, capsys, "/resume")  # the fixture's input fails the test
    assert handled and finished == [] and agent.calls == [] and snapshot(home) == before
    assert f"Resumable: {label} {key}" in shown and "needs_reconciliation" in shown and "1d ago" in shown
    assert f"/resume {key}" in shown and "Nothing resumed" in shown


@pytest.mark.parametrize("answer", ["n", "", "no", "none", "1"])
@pytest.mark.parametrize("make", [lambda home: code_task(home),
                                  lambda home: investigation(home, status="needs_reconciliation")],
                         ids=["code", "investigation"])
def test_a_single_proposal_needs_a_y_at_the_terminal(home, capsys, monkeypatch, finished, make, answer):
    key = make(home)
    before = snapshot(home)
    asked = tty(monkeypatch, answer)
    handled, shown, agent = run(home, capsys, "/resume")
    assert handled and finished == [] and snapshot(home) == before and "Nothing resumed" in shown
    assert key in asked[0] and "may repeat an effect that is already recorded as uncertain" in asked[0]
    assert "[y/N]" in asked[0]


@pytest.mark.parametrize("make, label", [
    (lambda home: code_task(home), "coding task"),
    (lambda home: investigation(home, status="needs_reconciliation"), "investigation"),
], ids=["code", "investigation"])
def test_a_single_proposal_runs_after_y(home, capsys, monkeypatch, finished, make, label):
    key = make(home)
    asked = tty(monkeypatch, "y")
    handled, shown, agent = run(home, capsys, "/resume")
    assert handled and finished == [key] and agent.calls == [] and len(asked) == 1
    assert f"Resume {label} {key}?" in asked[0] and '"resumed"' in shown


def test_a_paused_batch_asks_without_the_uncertain_warning(home, capsys, monkeypatch, finished):
    key = investigation(home, status="completed", result={"status": "paused"})
    asked = tty(monkeypatch, "yes")
    run(home, capsys, "/resume")
    assert finished == [key] and "uncertain" not in asked[0] and key in asked[0]


# --- Several candidates: numbered list, then the operator's choice ------------------

def several(home):
    ssh_check(home)
    turn(home)
    return code_task(home)


def test_several_candidates_are_listed_in_precedence_order_and_a_number_runs_one(
        home, capsys, monkeypatch, finished):
    key = several(home)
    before = snapshot(home)
    seen, asked = [], []
    monkeypatch.setattr(sys, "stdin", TTY())

    def answer(prompt=""):
        seen.append(snapshot(home))
        asked.append(prompt)
        return "3" if len(asked) == 1 else "y"

    monkeypatch.setattr("builtins.input", answer)
    handled, shown, agent = run(home, capsys, "/resume")
    assert handled and seen == [before, before]  # nothing changed before the choice and the y
    rows = [line.strip() for line in shown.splitlines() if line.strip()[:2] in {"1.", "2.", "3."}]
    assert len(rows) == 3
    assert rows[0].startswith("1. SSH check") and "fixture" in rows[0] and "blocked" in rows[0]
    assert rows[1].startswith("2. model turn") and CHECKPOINT in rows[1] and "unfinished" in rows[1]
    assert rows[2].startswith("3. coding task") and key in rows[2] and "ago" in rows[2]
    assert "none" in asked[0] and key in asked[1] and "[y/N]" in asked[1]
    assert finished == [key] and agent.calls == [] and home.ssh_attempts == []


def test_a_numbered_proposal_still_needs_its_y(home, capsys, monkeypatch, finished):
    several(home)
    before = snapshot(home)
    tty(monkeypatch, "3", "n")
    handled, shown, agent = run(home, capsys, "/resume")
    assert handled and finished == [] and snapshot(home) == before and "Nothing resumed" in shown


def test_choosing_the_turn_runs_only_the_turn(home, capsys, monkeypatch, finished):
    several(home)
    tty(monkeypatch, "2")
    handled, shown, agent = run(home, capsys, "/resume")
    assert agent.calls == [(None, True)] and finished == [] and home.ssh_attempts == []


@pytest.mark.parametrize("answer", ["none", "NONE", "", "7", "0", "turn"])
def test_none_or_an_invalid_answer_resumes_nothing(home, capsys, monkeypatch, finished, answer):
    several(home)
    before = snapshot(home)
    tty(monkeypatch, answer)
    handled, shown, agent = run(home, capsys, "/resume")
    assert handled and "Nothing resumed" in shown
    assert snapshot(home) == before and finished == [] and agent.calls == [] and home.ssh_attempts == []


def test_an_interrupted_prompt_resumes_nothing(home, capsys, monkeypatch, finished):
    several(home)
    before = snapshot(home)
    monkeypatch.setattr(sys, "stdin", TTY())

    def interrupted(prompt=""):
        raise EOFError

    monkeypatch.setattr("builtins.input", interrupted)
    handled, shown, agent = run(home, capsys, "/resume")
    assert handled and "Nothing resumed" in shown and snapshot(home) == before


def test_without_a_terminal_several_candidates_are_listed_and_nothing_runs(home, capsys, finished):
    key = several(home)
    before = snapshot(home)
    handled, shown, agent = run(home, capsys, "/resume")  # the fixture's input fails the test
    assert handled and "1. SSH check" in shown and "2. model turn" in shown and key in shown
    assert "/resume <id>" in shown and "Nothing resumed" in shown
    assert snapshot(home) == before and finished == [] and agent.calls == [] and home.ssh_attempts == []


def test_the_listed_id_resumes_an_ssh_check_or_the_turn(home, capsys, finished):
    several(home)
    handled, shown, agent = run(home, capsys, "/resume fixture")
    assert handled and home.ssh_attempts == ["fixture"] and agent.calls == [] and finished == []
    handled, shown, agent = run(home, capsys, "/resume " + CHECKPOINT)
    assert handled and agent.calls == [(None, True)] and finished == []


# --- Nothing resumable: say so and point at what needs reconciliation ---------------

def test_nothing_to_resume_lists_what_needs_reconciliation(home, capsys, finished):
    turn(home, inflight=True, local_inflight_step=STEP)
    home.store.put("egin_effect_intents", CHECKPOINT, {"step": STEP})
    uncertain = code_task(home, checkpoint=None)
    remembered = proposal(home, "remember", {"project": "coffee", "text": "x"}, status="needs_reconciliation")
    proposal(home, "remember", {"project": "coffee", "text": "y"}, status="needs_reconciliation",
             session="other-session")
    before = snapshot(home)
    handled, shown, agent = run(home, capsys, "/resume")
    assert handled and "Nothing to resume" in shown
    assert f"/work {uncertain}" in shown and f"/work {remembered}" in shown
    assert "model turn" in shown and "may have had an effect" in shown and "/work" in shown
    assert "other-session" not in shown and shown.count("/work p-") == 2
    assert snapshot(home) == before and agent.calls == [] and finished == []


def test_nothing_at_all(home, capsys):
    handled, shown, agent = run(home, capsys, "/resume")
    assert handled and "Nothing to resume in this session" in shown and agent.calls == []
    assert "reconciliation" not in shown


@pytest.mark.parametrize("state, intent", [
    ({"inflight": True, "local_inflight_step": STEP}, {"step": STEP}),
    ({"inflight": True}, None),
    ({"inflight": True, "local_inflight_step": "short"}, None),
    ({"status": "done", "inflight": True, "local_inflight_step": STEP}, None),
], ids=["recorded-intent", "legacy-inflight", "bad-marker", "not-running"])
def test_an_uncertain_turn_is_never_offered(home, capsys, monkeypatch, finished, state, intent):
    turn(home, **state)
    if intent:
        home.store.put("egin_effect_intents", CHECKPOINT, intent)
    ssh_check(home)
    handled, shown, agent = run(home, capsys, "/resume")
    # The SSH check is the only candidate; the turn is shown as needing reconciliation.
    assert home.ssh_attempts == ["fixture"] and agent.calls == []
    assert "Resuming SSH check fixture" in shown and "may have had an effect" in shown
    assert "use the pinned version or start a new chat with amazonia chat --new-session" in shown
    handled, shown, agent = run(home, capsys, "/resume " + CHECKPOINT)
    assert handled and agent.calls == [] and "/work" in shown


@pytest.mark.parametrize("state", [{"status": "idle"}, {"status": "done"}])
def test_a_settled_turn_is_not_offered(home, capsys, state):
    home.store.put("egin_sessions", CHECKPOINT, state)
    handled, shown, agent = run(home, capsys, "/resume")
    assert handled and agent.calls == [] and "Nothing to resume" in shown and "attention" not in shown


@pytest.mark.parametrize("status", ["waiting", "cancelled"])
def test_a_stopped_turn_is_listed_with_the_banner_text(home, capsys, status):
    from amazonia.chat_banner import stopped
    home.store.put("egin_sessions", CHECKPOINT, {"status": status})
    handled, shown, agent = run(home, capsys, "/resume")
    assert handled and agent.calls == [] and "Nothing to resume" in shown
    assert f"model turn {CHECKPOINT}: {stopped(home.store, {'status': status})}" in shown
    assert f"last turn stopped ({status}) and cannot continue" in shown
    assert "start a new chat with amazonia chat --new-session --state <dir> (/work shows it)" in shown


def test_a_blocked_turn_is_listed_with_work(home, capsys):
    home.store.put("egin_sessions", CHECKPOINT, {"status": "idle", "task": {"phase": "blocked"}})
    handled, shown, agent = run(home, capsys, "/resume")
    assert handled and agent.calls == [] and "Nothing to resume" in shown
    assert f"model turn {CHECKPOINT}: last turn blocked by a failed tool  |  /work" in shown


def test_unreadable_timestamps_do_not_break_the_survey(home, capsys, finished):
    first = code_task(home, status="executing", checkpoint=None, task_id="fix-a")
    second = code_task(home, status="executing", checkpoint=None, task_id="fix-b")
    record = home.store.get("proposals", second)
    home.store.put("proposals", second, {**record, "started_at": "yesterday"})
    handled, shown, agent = run(home, capsys, "/resume")
    assert handled and "Nothing to resume" in shown and finished == []
    assert f"/work {first}" in shown and f"/work {second}" in shown


def test_unsettled_proposals_that_cannot_resume_are_listed(home, capsys, finished):
    running = code_task(home, status="executing", checkpoint=None, task_id="fix-run")
    batch = proposal(home, "investigate_code", {**INVESTIGATION, "batch_id": "b-x"}, status="executing",
                     started=False)
    settled = proposal(home, "investigate_dossier", {**INVESTIGATION, "batch_id": "b-y"},
                       status="needs_reconciliation", result={"status": "partial"})
    campaign = proposal(home, "submit_campaign", {"contract": {}}, status="executing")
    proposal(home, "remember", {"project": "coffee", "text": "done"}, status="completed")
    before = snapshot(home)
    handled, shown, agent = run(home, capsys, "/resume")
    assert handled and "Nothing to resume" in shown and finished == [] and snapshot(home) == before
    rows = {line.split(":")[0].strip(): line for line in shown.splitlines() if "/work p-" in line}
    assert set(rows) == {f"coding task {running}", f"investigation {batch}", f"investigation {settled}",
                         f"submit_campaign {campaign}"}
    for key in (running, batch, campaign):
        line = next(line for line in rows.values() if key in line)
        assert "executing: may still be running or was interrupted" in line and line.endswith("  |  /work " + key)
    assert "no safe coding checkpoint" in rows[f"coding task {running}"]
    assert f"needs reconciliation  |  /work {settled}" in rows[f"investigation {settled}"]


# --- /resume <id> dispatches a proposal to its kind ---------------------------------

def test_resume_id_dispatches_to_the_right_kind(home, capsys, finished):
    code = code_task(home)
    batch = investigation(home)
    assert run(home, capsys, "/resume " + code)[0] and finished == [code]
    assert run(home, capsys, "/resume " + batch)[0] and finished == [code, batch]


def test_resume_id_refusals_are_the_underlying_refusals(home, capsys, finished):
    unsafe = code_task(home, checkpoint=None)
    with pytest.raises(Blocked, match="No safe coding checkpoint"):
        run(home, capsys, "/resume " + unsafe)
    other = proposal(home, "remember", {"project": "coffee", "text": "x"}, status="needs_reconciliation")
    handled, shown, _ = run(home, capsys, "/resume " + other)
    assert handled and f"/work {other}" in shown and "cannot be resumed" in shown
    foreign = proposal(home, "code_task", {**CODE, "task_id": "fix-2"}, status="needs_reconciliation",
                       session="other-session")
    with pytest.raises(Blocked, match="Unknown proposal"):
        run(home, capsys, "/resume " + foreign)
    handled, shown, _ = run(home, capsys, "/resume no-such-thing")
    assert handled and "Nothing to resume with id no-such-thing" in shown
    handled, shown, _ = run(home, capsys, "/resume ../bad id")
    assert handled and "Nothing to resume with id" in shown
    assert finished == []


# --- Aliases keep their behaviour ---------------------------------------------------

def test_resume_turn_alias_goes_straight_to_the_turn(home, capsys):
    ssh_check(home)
    turn(home)
    handled, shown, agent = run(home, capsys, "/resume-turn")
    assert handled and agent.calls == [(None, True)] and home.ssh_attempts == []


def test_resume_code_and_investigation_aliases(home, capsys, finished):
    code = code_task(home)
    batch = investigation(home)
    assert run(home, capsys, "/resume-code " + code)[0] and finished == [code]
    assert run(home, capsys, "/resume-investigation " + batch)[0] and finished == [code, batch]
    with pytest.raises(Blocked, match="Only an interrupted approved coding task"):
        run(home, capsys, "/resume-code " + batch)
    with pytest.raises(Blocked, match="Only an approved investigation"):
        run(home, capsys, "/resume-investigation " + code)


def test_help_lists_resume_first_and_marks_the_aliases(home, capsys):
    handled, shown, _ = run(home, capsys, "/help")
    rows = [line for line in shown.splitlines() if line.strip()]
    assert rows[0].startswith("/resume [id]")
    for alias in ("/resume-turn", "/resume-code <id>", "/resume-investigation <id>"):
        line = next(row for row in rows if row.startswith(alias + " "))
        assert "alias" in line.lower()
        assert rows.index(line) < 4


# --- The selector and the resume functions share one rule ---------------------------

CODE_CASES = [(status, started, checkpoint)
              for status in ("pending", "executing", "needs_reconciliation", "completed", "failed")
              for started in (True, False)
              for checkpoint in (None, "ready_to_verify", "completed", "checking", "model_turn", "running")]
INVESTIGATION_CASES = [(status, started, result)
                       for status in ("pending", "executing", "needs_reconciliation", "completed", "failed")
                       for started in (True, False)
                       for result in (None, "paused", "completed", "partial", "cancelled")]


def test_offered_code_tasks_are_exactly_those_resume_code_accepts(home, finished):
    from amazonia.chat_resume import candidates
    actions = Actions(home)
    for index, (status, started, checkpoint) in enumerate(CODE_CASES):
        task_id = f"fix-{index}"
        proposal(home, "code_task", {**CODE, "task_id": task_id}, status=status, started=started)
        if checkpoint:
            home.store.put("worker_runs", "w-" + digest(["repo-1", task_id])[:40], {"status": checkpoint})
    offered = {row["id"] for row in candidates(home.store, SESSION, CHECKPOINT) if row["kind"] == "code"}
    for row in home.store.items("proposals"):
        try:
            actions.resume_code(row["id"], SESSION)
            accepted = True
        except Blocked:
            accepted = False
        assert (row["id"] in offered) == accepted, row
    assert offered and len(offered) < len(CODE_CASES)


def test_offered_investigations_are_those_resume_investigation_continues(home, finished):
    from amazonia.chat_resume import candidates
    actions = Actions(home)
    for index, (status, started, result) in enumerate(INVESTIGATION_CASES):
        extra = {"result": {"status": result}} if result else {}
        proposal(home, "investigate_code", {**INVESTIGATION, "batch_id": f"b-{index}"}, status=status,
                 started=started, **extra)
    offered = {row["id"] for row in candidates(home.store, SESSION, CHECKPOINT)
               if row["kind"] == "investigation"}
    for row in home.store.items("proposals"):
        before = len(finished)
        try:
            actions.resume_investigation(row["id"], SESSION)
            continued = len(finished) > before  # a settled batch only returns its receipt
        except Blocked:
            continued = False
        assert (row["id"] in offered) == continued, row
    assert offered


def test_a_changed_proposal_is_not_offered(home, capsys, finished):
    key = code_task(home)
    record = home.store.get("proposals", key)
    home.store.put("proposals", key, {**record, "parameters": {**record["parameters"], "objective": "x"}})
    handled, shown, _ = run(home, capsys, "/resume")
    assert handled and finished == [] and "Nothing to resume" in shown and f"/work {key}" in shown


def test_record_values_cannot_inject_lines(home, capsys, finished):
    home.store.put("ssh_verification", SESSION, {
        "alias": "fixture\n3. model turn forged", "status": "blocked", "stage": "tcp\nResuming forged",
        "attempts": 1, "observed_at": time.time()})
    turn(home)
    proposal(home, "investigate_code", INVESTIGATION, status="executing",
             result={"status": "paused\r\n  9. SSH check forged"})
    proposal(home, "remember\nApproved: yes", {"text": "x"}, status="executing")
    home.store.put("egin_sessions", CHECKPOINT, {"status": "stopped\nResuming forged"})
    handled, shown, agent = run(home, capsys, "/resume")
    lines = [line.strip() for line in shown.splitlines()]
    assert not any(line.startswith(("3. model turn forged", "Resuming forged", "9. SSH check forged",
                                    "Approved: yes")) for line in lines), shown
    assert "fixture 3. model turn forged" in shown and finished == [] and agent.calls == []


# --- HEAD's behaviour of the resume functions, written out literally -----------------
# Independent of resume_rules: each row was the result of Actions.resume_code or
# Actions.resume_investigation at the commit before resume behavior (8eb0d20).

CODE_TABLE = """
action            status                started  worker           outcome
code_task         executing             yes      ready_to_verify  resume
code_task         executing             yes      completed        resume
code_task         executing             yes      checking         resume
code_task         executing             yes      model_turn       resume
code_task         executing             yes      running          no-checkpoint
code_task         executing             yes      failed           no-checkpoint
code_task         executing             yes      absent           no-checkpoint
code_task         executing             yes      empty            no-checkpoint
code_task         executing             yes      list             AttributeError
code_task         executing             yes      text             AttributeError
code_task         executing             no       ready_to_verify  not-interrupted
code_task         executing             zero     ready_to_verify  not-interrupted
code_task         needs_reconciliation  yes      ready_to_verify  resume
code_task         needs_reconciliation  yes      model_turn       resume
code_task         needs_reconciliation  yes      absent           no-checkpoint
code_task         needs_reconciliation  yes      list             AttributeError
code_task         needs_reconciliation  no       ready_to_verify  not-interrupted
code_task         pending               yes      ready_to_verify  not-interrupted
code_task         pending               no       ready_to_verify  not-interrupted
code_task         completed             yes      ready_to_verify  not-interrupted
code_task         failed                yes      ready_to_verify  not-interrupted
code_task         rejected              yes      ready_to_verify  not-interrupted
investigate_code  needs_reconciliation  yes      ready_to_verify  not-interrupted
remember          executing             yes      ready_to_verify  not-interrupted
"""

INVESTIGATION_TABLE = """
action               status                started  result     outcome
investigate_code     executing             yes      absent     continue
investigate_code     executing             yes      paused     continue
investigate_code     executing             yes      empty      continue
investigate_code     executing             yes      completed  receipt
investigate_code     executing             yes      partial    receipt
investigate_code     executing             yes      cancelled  receipt
investigate_code     executing             yes      none       AttributeError
investigate_code     needs_reconciliation  yes      absent     continue
investigate_code     needs_reconciliation  yes      partial    receipt
investigate_code     completed             yes      paused     continue
investigate_code     completed             yes      absent     continue
investigate_code     completed             yes      completed  receipt
investigate_code     executing             no       absent     refused
investigate_code     executing             zero     absent     refused
investigate_code     pending               yes      absent     refused
investigate_code     failed                yes      absent     refused
investigate_code     rejected              yes      paused     refused
investigate_dossier  executing             yes      absent     continue
investigate_dossier  completed             yes      cancelled  receipt
code_task            executing             yes      absent     refused
"""

WORKERS = {"absent": None, "empty": {}, "list": [], "text": "ready_to_verify"}
RESULTS = {"absent": None, "empty": {}, "none": None}
STARTED = {"yes": 1798192800.0, "no": None, "zero": 0}


def _table(text):
    header, *rows = [line.split() for line in text.strip().splitlines()]
    return [dict(zip(header, row)) for row in rows]


def _table_proposals(home):
    """Write every row of both tables as a proposal; return [(id, row, kind)]."""
    made = []
    for index, row in enumerate(_table(CODE_TABLE)):
        task_id = f"t-{index}"
        extra = {} if STARTED[row["started"]] is None else {"started_at": STARTED[row["started"]]}
        key = proposal(home, row["action"], {**CODE, "task_id": task_id}, status=row["status"], started=False,
                       **extra)
        worker = WORKERS.get(row["worker"], {"status": row["worker"]})
        if row["worker"] != "absent":
            home.store.put("worker_runs", "w-" + digest(["repo-1", task_id])[:40], worker)
        made.append((key, row, "code"))
    for index, row in enumerate(_table(INVESTIGATION_TABLE)):
        extra = {} if STARTED[row["started"]] is None else {"started_at": STARTED[row["started"]]}
        if row["result"] != "absent":
            extra["result"] = RESULTS.get(row["result"], {"status": row["result"]})
        key = proposal(home, row["action"], {**INVESTIGATION, "batch_id": f"t-{index}"}, status=row["status"],
                       started=False, **extra)
        made.append((key, row, "investigation"))
    return made


REFUSALS = {"no-checkpoint": "No safe coding checkpoint", "not-interrupted": "Only an interrupted approved",
            "refused": "Only an approved investigation"}


def test_resume_functions_match_the_literal_table(home, finished):
    actions = Actions(home)
    for key, row, kind in _table_proposals(home):
        resume = actions.resume_code if kind == "code" else actions.resume_investigation
        before = len(finished)
        outcome = row["outcome"]
        if outcome == "AttributeError":
            with pytest.raises(AttributeError):
                resume(key, SESSION)
        elif outcome in REFUSALS:
            with pytest.raises(Blocked, match=REFUSALS[outcome]):
                resume(key, SESSION)
        elif outcome == "receipt":
            assert resume(key, SESSION) == home.store.get("proposals", key)["result"], row
        else:
            assert resume(key, SESSION) == {"resumed": key}, row
        assert len(finished) - before == (outcome in {"resume", "continue"}), row
    with pytest.raises(Blocked, match="Unknown proposal"):
        actions.resume_code("p-missing", SESSION)
    code = code_task(home)
    with pytest.raises(Blocked, match="Unknown proposal"):
        actions.resume_code(code, "other-session")
    record = home.store.get("proposals", code)
    home.store.put("proposals", code, {**record, "parameters": {**record["parameters"], "write": False}})
    with pytest.raises(Blocked, match="Proposal changed"):
        actions.resume_code(code, SESSION)


def test_the_selector_offers_exactly_the_tables_resumable_rows(home):
    from amazonia.chat_resume import candidates
    made = _table_proposals(home)
    offered = {row["id"] for row in candidates(home.store, SESSION, CHECKPOINT)}
    # A row of the other kind (an investigation in the code table) is judged by its own function.
    own = {key for key, row, kind in made
           if (row["action"] == "code_task") == (kind == "code") and row["action"] != "remember"}
    assert offered & own == {key for key, row, _ in made if row["outcome"] in {"resume", "continue"}}
    assert offered - own == {key for key, row, kind in made
                             if kind == "code" and row["action"] == "investigate_code"}
