"""status and answer from the cluster login node, with no Home involved.

A researcher in a plain SSH or Open OnDemand shell runs the Remote's own installation.
`remote-status` is read-only; `remote-answer` reads the answer from stdin or a prompt
(never argv), shows the question and answer, asks for a typed confirmation and records it
through the same project_answers path Home's answer directive uses.
"""
import hashlib
import io
import json
import os
import sys
from pathlib import Path

import pytest

from amazonia import remote_login
from amazonia.project_runtime import directive
from amazonia.storage import Blocked, Store

from . import test_r38_answer as p53

QUESTION, ask = p53.QUESTION, p53.ask
project = p53.project  # the project answer behavior fixture Remote store

REV = "a" * 40


def snapshot(root: Path):
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(root.rglob("*")) if p.is_file() and "locks" not in p.parts}


class Terminal:
    """A scripted controlling terminal: prompts, output and typed lines are recorded."""

    def __init__(self, *lines):
        self.lines, self.prompts, self.output = list(lines), [], ""

    def write(self, text):
        self.output += text

    def read_line(self, prompt):
        self.prompts.append(prompt)
        self.write(prompt)
        if not self.lines:
            raise EOFError
        line = self.lines.pop(0)
        if isinstance(line, BaseException):
            raise line
        return line


def run_answer(store, project_id, question, *lines, env=None, factory=None):
    terminal, err = Terminal(*lines), io.StringIO()
    code = remote_login.answer_command(
        store, project_id, question, env=env or {}, err=err,
        terminal_factory=factory or (lambda: terminal))
    return code, terminal.output + err.getvalue(), terminal


# --- state directory: found the way the Remote RPC finds it ---------------------------

def installation(tmp_path, revision=REV):
    root = tmp_path / "remote-root"
    prefix = root / "revisions" / revision / ".venv"
    (prefix / "bin").mkdir(parents=True)
    store = Store(root / "state")
    store.put("host", "config", {"id": "testhost", "revision": REV, "roots": ["/srv/amazonia"],
                                 "python": (prefix / "bin" / "python").as_posix()})
    store.put("host", "state_schema", {"version": 1, "installed_revision": REV})
    return root, prefix


def test_state_dir_is_derived_from_the_running_installation(tmp_path):
    root, prefix = installation(tmp_path)
    assert remote_login.locate_state(None, prefix=prefix).resolve() == (root / "state").resolve()


def test_outside_an_installation_is_refused_even_with_state(tmp_path):
    root, _ = installation(tmp_path)
    for explicit in (None, root / "state"):
        with pytest.raises(Blocked, match="not an installed AMAZONIA Remote"):
            remote_login.locate_state(explicit, prefix=tmp_path / "venv")


def test_state_dir_of_another_revision_is_refused(tmp_path):
    root, prefix = installation(tmp_path)
    other = prefix.parents[1] / ("b" * 40) / ".venv"
    (other / "bin").mkdir(parents=True)
    for explicit in (None, root / "state"):
        with pytest.raises(Blocked, match="revision"):
            remote_login.locate_state(explicit, prefix=other)


def test_same_revision_in_another_root_is_refused(tmp_path):
    root, _ = installation(tmp_path)
    copy = tmp_path / "copy" / "revisions" / REV / ".venv"
    (copy / "bin").mkdir(parents=True)
    with pytest.raises(Blocked, match="revision"):
        remote_login.locate_state(root / "state", prefix=copy)


def test_explicit_state_must_be_a_configured_remote(tmp_path):
    root, prefix = installation(tmp_path)
    assert remote_login.locate_state(root / "state", prefix=prefix) == root / "state"
    with pytest.raises(Blocked, match="not configured"):
        remote_login.locate_state(tmp_path / "empty", prefix=prefix)
    assert not (tmp_path / "empty").exists()


# --- remote-status ----------------------------------------------------------------------

def test_status_shows_project_owner_job_progress_and_open_question(project):
    store, grant, _ = project
    store.put("autonomous_controllers", grant.id, {"attempts": [{"number": 1, "job_id": "4242"}]})
    store.put("knowledge_outbox", "k-1", {"project": grant.id, "category": "progress",
                                          "text": "Assembly at 40%", "id": "k-1"})
    store.put("states", "c-1", {"id": "c-1", "status": "running", "steps": {}})
    question = ask(store, grant)
    before = snapshot(store.root)
    text = remote_login.status_text(store)
    data = json.loads(remote_login.status_text(store, as_json=True))
    assert snapshot(store.root) == before
    for expected in (grant.id, "waiting_science", "4242", "Assembly at 40%", question["id"],
                     QUESTION, "c-1", "running", "remote-answer"):
        assert expected in text
    row = data["projects"][0]
    assert row["question"] == question and row["owner_job"] == "4242"
    assert row["last_progress"] == "Assembly at 40%"
    assert data["campaigns"][0]["id"] == "c-1" and data["host"] == "testhost"


def test_status_with_nothing_registered(tmp_path):
    root, _ = installation(tmp_path)
    text = remote_login.status_text(Store(root / "state"))
    assert "testhost" in text and "No projects" in text


# --- remote-answer ----------------------------------------------------------------------

def test_answer_text_never_comes_from_argv_and_there_is_no_yes():
    parser = remote_login.build_parser()
    for extra in (["Use 5 kb"], ["--yes"]):
        with pytest.raises(SystemExit):
            parser.parse_args(["remote-answer", "blueberry", "q-" + "0" * 20, *extra])
    args = parser.parse_args(["remote-answer", "blueberry", "q-" + "0" * 20])
    assert not hasattr(args, "answer") and not hasattr(args, "yes")


def test_answer_shows_question_and_answer_and_needs_typed_confirmation(project):
    store, grant, launched = project
    question = ask(store, grant)
    code, out, terminal = run_answer(store, grant.id, question["id"],
                                     "Use 5 kb; 3 kb merged haplotypes.", question["id"])
    assert code == 0 and launched == [grant.id]
    assert QUESTION in out and "Use 5 kb; 3 kb merged haplotypes." in out
    assert question["id"] in terminal.prompts[1]
    record = store.get("researcher_answers", question["id"])
    assert record["text"] == "Use 5 kb; 3 kb merged haplotypes."
    assert (record["approved_by"], record["drafted_by"], record["via"]) == (
        "researcher", "researcher", "login-node terminal")
    assert store.get("autonomous_projects", grant.id)["status"] == "authorized"
    events = [e for e in store.items("autonomous_events") if e["type"] == "researcher_answered"]
    assert len(events) == 1 and events[0]["payload"]["from"] == "researcher"


@pytest.mark.parametrize("lines", [("Use 5 kb", ""), ("Use 5 kb", "yes"), ("Use 5 kb", "y"),
                                   ("Use 5 kb", "q-" + "1" * 20), ("Use 5 kb",), (),
                                   ("Use 5 kb", KeyboardInterrupt()), (KeyboardInterrupt(),),
                                   ("", "x"), ("ok\x1b[2J", "x")])
def test_without_answer_and_typed_confirmation_nothing_is_recorded(project, lines):
    store, grant, launched = project
    question = ask(store, grant)
    before = snapshot(store.root)
    code, out, _ = run_answer(store, grant.id, question["id"], *lines)
    assert code == 1 and "not recorded" in out
    assert snapshot(store.root) == before and launched == []


@pytest.mark.parametrize("variable", ["SLURM_JOB_ID", "AMAZONIA_IN_JOB"])
def test_refused_inside_a_batch_job_before_opening_the_terminal(project, variable):
    store, grant, launched = project
    question = ask(store, grant)
    opened = []
    code, out, _ = run_answer(store, grant.id, question["id"], "Use 5 kb", question["id"],
                              env={variable: "1"}, factory=lambda: opened.append(1))
    assert code == 1 and "batch job" in out and opened == [] and launched == []
    assert store.get("researcher_answers", question["id"]) is None


def test_refused_without_a_controlling_terminal(project, monkeypatch):
    store, grant, launched = project
    question = ask(store, grant)
    if os.name == "nt":
        with pytest.raises(Blocked, match="Linux"):
            remote_login.open_terminal()
    else:
        monkeypatch.setattr("builtins.open", lambda *a, **k: (_ for _ in ()).throw(OSError("no tty")))
        with pytest.raises(Blocked, match="controlling terminal"):
            remote_login.open_terminal()
    code, out, _ = run_answer(store, grant.id, question["id"],
                              factory=lambda: (_ for _ in ()).throw(Blocked("needs a controlling terminal")))
    assert code == 1 and "controlling terminal" in out and launched == []
    assert store.get("researcher_answers", question["id"]) is None


def test_question_and_status_text_cannot_drive_the_terminal(project):
    store, grant, launched = project
    functions = {f.__name__: f for f in __import__("amazonia.project_runtime", fromlist=["x"])
                 ._turn_functions(store, grant, {}, None)}
    functions["request_scientific_decision"]("Pick\x1b]0;owned\x07 one\x9b2J\u202e?")
    row = store.get("autonomous_projects", grant.id)
    store.put("autonomous_projects", grant.id, {**row, "reason": "bad\x1b[31m"})
    store.put("knowledge_outbox", "k-1", {"project": grant.id, "category": "progress",
                                          "text": "40%\u2028\x1b[2K"})
    from amazonia.project_authorization import project_status
    question = project_status(store, grant.id)["question"]
    text = remote_login.status_text(store)
    code, out, _ = run_answer(store, grant.id, question["id"], "Use 5 kb", "wrong")
    for shown in (text, out, remote_login.status_text(store, as_json=True)):
        assert not any(c in shown for c in "\x1b\x07\x9b\u202e\u2028")
    assert "\\u001b" in text and "\\u001b" in out


def test_unparseable_outbox_notes_are_skipped(project):
    store, grant, _ = project
    (store.root / "knowledge_outbox").mkdir(exist_ok=True)
    (store.root / "knowledge_outbox" / "k-bad.json").write_text("{not json", encoding="utf-8")
    (store.root / "knowledge_outbox" / "k-list.json").write_text("[1]", encoding="utf-8")
    assert grant.id in remote_login.status_text(store)


def test_unknown_or_closed_question_is_refused_before_prompting(project):
    store, grant, launched = project
    ask(store, grant)
    code, out, terminal = run_answer(store, grant.id, "q-" + "0" * 20, "Use 5 kb", "q-" + "0" * 20)
    assert code == 1 and "No open question" in out and terminal.prompts == []


def test_home_sees_the_login_node_answer_and_cannot_answer_again(project):
    store, grant, launched = project
    question = ask(store, grant)
    assert run_answer(store, grant.id, question["id"], "Use 5 kb", question["id"])[0] == 0
    with pytest.raises(Blocked, match="already answered on the login-node terminal"):
        directive(store, grant.id, "answer", question=question["id"], answer="Use 3 kb")
    events = [e for e in store.items("autonomous_events") if e["type"] == "researcher_answered"]
    assert len(events) == 1
    from amazonia.project_authorization import project_status
    assert "question" not in project_status(store, grant.id)


def test_question_answered_by_home_meanwhile_is_refused_under_the_lock(project, monkeypatch):
    store, grant, launched = project
    question = ask(store, grant)

    class Racing(Terminal):
        def read_line(self, prompt):
            line = super().read_line(prompt)
            if "question ID" in prompt:
                directive(store, grant.id, "answer", question=question["id"], answer="Home text")
            return line
    racing = Racing("Use 5 kb", question["id"])
    code = remote_login.answer_command(store, grant.id, question["id"], env={},
                                       terminal_factory=lambda: racing)
    assert code == 1 and "already answered on the Home terminal" in racing.output
    assert store.get("researcher_answers", question["id"])["text"] == "Home text"
    assert launched == [grant.id]


def test_second_login_node_answer_does_not_relaunch(project):
    store, grant, launched = project
    question = ask(store, grant)
    run_answer(store, grant.id, question["id"], "Use 5 kb", question["id"])
    code, out, _ = run_answer(store, grant.id, question["id"], "Use 3 kb", question["id"])
    assert code == 1 and "already answered" in out and launched == [grant.id]


def test_answer_channels_are_immutable():
    from amazonia import project_answers
    with pytest.raises(TypeError):
        project_answers.HOME["via"] = "login-node terminal"
    with pytest.raises(ValueError, match="channel"):
        project_answers.answer(None, "p", "q-" + "0" * 20, "x", source={"via": "argv"})


def test_cli_entry_points_exist(monkeypatch, tmp_path):
    from amazonia import cli
    monkeypatch.setattr(sys, "argv", ["amazonia", "remote-status", "--state", str(tmp_path / "x")])
    assert cli.parse().command == "remote-status"
    monkeypatch.setattr(sys, "argv", ["amazonia", "remote-answer", "p", "q-" + "0" * 20])
    args = cli.parse()
    assert args.command == "remote-answer" and args.project == "p"


def test_cli_status_runs_end_to_end(monkeypatch, tmp_path, capsys):
    from amazonia import cli
    root, prefix = installation(tmp_path)
    monkeypatch.setattr(sys, "prefix", str(prefix))
    monkeypatch.setattr(sys, "argv", ["amazonia", "remote-status", "--json"])
    assert cli.main() == 0
    assert json.loads(capsys.readouterr().out)["host"] == "testhost"


def test_cli_errors_are_one_line_not_a_traceback(monkeypatch, tmp_path, capsys):
    root, prefix = installation(tmp_path)
    monkeypatch.setattr(sys, "prefix", str(prefix))
    args = remote_login.build_parser().parse_args(["remote-status", "--state", str(tmp_path / "none")])
    assert remote_login.cli(args) == 1
    err = capsys.readouterr().err
    assert err.startswith("AMAZONIA: Remote installation not configured") and "Traceback" not in err
    monkeypatch.setattr(remote_login, "status_text", lambda *a, **k: (_ for _ in ()).throw(KeyboardInterrupt()))
    assert remote_login.cli(remote_login.build_parser().parse_args(["remote-status"])) == 130
