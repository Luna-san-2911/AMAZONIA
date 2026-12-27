"""Researcher commands on the cluster login node: remote-status and remote-answer (R38 P5.4).

They run from the Remote's own installation, in a plain SSH or Open OnDemand shell, as
the account that owns it; Home is not involved. remote-status only reads the Remote
store. remote-answer records an answer through project_answers.answer, the same path as
Home's answer directive, under the same project lock, so a question is answered once and
the owner is launched by the same intent-recorded launch_project.

remote-answer is interactive only. The answer is never taken from argv (visible in `ps`)
or stdin: the answer and a retyped question-ID confirmation are read from the controlling
terminal (/dev/tty), and the command refuses inside a batch job (SLURM_JOB_ID or
AMAZONIA_IN_JOB set) or when no controlling terminal can be opened. There is no scripted
path. This is defence in depth against a project owner job answering its own question,
not a hard boundary: code running as the same uid can write the Remote store directly.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import unicodedata
from pathlib import Path

from .remote_config import config_for
from .storage import Blocked, Store

_INSTALLED = re.compile(r"[0-9a-f]{40}")
JOB_VARIABLES = ("SLURM_JOB_ID", "AMAZONIA_IN_JOB")
COMMANDS = ("remote-status", "remote-answer", "cluster-sandbox")


def safe(text) -> str:
    """Neutralise C0/C1 controls (ESC included), Cf and line/paragraph separators."""
    return "".join(f"\\u{ord(c):04x}" if unicodedata.category(c) in {"Cc", "Cf", "Zl", "Zp"}
                   else c for c in str(text))


def locate_state(explicit: Path | None, *, prefix: Path | None = None) -> Path:
    """The Remote store, found as Home's RPC finds it: <root>/state beside
    <root>/revisions/<revision>/.venv, the interpreter Home runs `_rpc --state` with.
    An explicit --state must still belong to this running installation."""
    venv = Path(prefix if prefix is not None else sys.prefix).resolve()
    revision = venv.parent.name
    if venv.name != ".venv" or venv.parent.parent.name != "revisions" \
            or not _INSTALLED.fullmatch(revision):
        raise Blocked("This is not an installed AMAZONIA Remote; run the Remote's own "
                      "<root>/revisions/<revision>/.venv/bin/amazonia")
    state = Path(explicit).expanduser() if explicit is not None else venv.parents[2] / "state"
    if not (state / "host" / "config.json").is_file():
        raise Blocked(f"Remote installation not configured at {state}")
    config = config_for(Store(state))
    configured = Path(config["python"]).parent.parent.resolve()
    if config["revision"] != revision or configured != venv:
        raise Blocked("This installation revision is not the configured Remote revision; "
                      "use " + config["python"].rsplit("/bin/", 1)[0] + "/bin/amazonia")
    return state


# --- remote-status (read-only) -----------------------------------------------------------

def _last_progress(store: Store, project: str, row: dict) -> str:
    """Newest progress note not yet delivered to Home, else the project's own summary."""
    folder = store.root / "knowledge_outbox"
    notes = []
    for path in folder.glob("*.json") if folder.is_dir() else ():
        try:
            note = json.loads(path.read_text(encoding="utf-8"))
            when = path.stat().st_mtime
        except (OSError, ValueError):
            continue
        if isinstance(note, dict) and note.get("project") == project \
                and note.get("category") == "progress":
            notes.append((when, str(note.get("text", ""))))
    if notes:
        return max(notes)[1]
    return row.get("summary") or row.get("last_event") or ""


def status(store: Store) -> dict:
    from .project_authorization import project_status
    config = config_for(store)
    projects = []
    for row in store.items("autonomous_projects"):
        view = project_status(store, row["id"])
        attempts = store.get("autonomous_controllers", row["id"], {}).get("attempts", [])
        projects.append({"id": row["id"], "status": row["status"],
                         "owner_job": attempts[-1].get("job_id") if attempts else None,
                         "updated_at": row.get("updated_at"), "reason": row.get("reason", ""),
                         "last_progress": _last_progress(store, row["id"], row),
                         "question": view.get("question"),
                         "campaigns": [c["id"] for c in view["campaigns"]]})
    campaigns = []
    for state in store.items("states"):
        attempts = store.get("controllers", state["id"], {}).get("attempts", [])
        campaigns.append({"id": state["id"], "status": state.get("status"),
                          "owner_job": attempts[-1].get("job_id") if attempts else None,
                          "updated_at": state.get("updated_at"),
                          "reason": state.get("reason") or "",
                          "accepted": bool(store.get("acceptances", state["id"]))})
    return {"host": config["id"], "revision": config["revision"],
            "projects": projects, "campaigns": campaigns}


def status_text(store: Store, *, as_json: bool = False) -> str:
    view = status(store)
    if as_json:
        return json.dumps(view, indent=2)  # ensure_ascii escapes every control character
    lines = [f"AMAZONIA Remote {safe(view['host'])} (revision {view['revision'][:12]})", ""]
    if not view["projects"]:
        lines.append("No projects on this Remote.")
    for p in view["projects"]:
        lines.append(f"Project {safe(p['id'])}: {safe(p['status'])}, "
                     f"owner job {safe(p['owner_job'] or 'none')}")
        if p["last_progress"]:
            lines.append("  Last progress: " + safe(p["last_progress"]))
        if p["reason"]:
            lines.append("  Reason: " + safe(p["reason"]))
        if p["question"]:
            q = p["question"]
            lines += ["  Open question " + safe(q["id"]) + ":", "    " + safe(q["text"]),
                      f"  Answer with: amazonia remote-answer {safe(p['id'])} {safe(q['id'])}"]
    if view["campaigns"]:
        lines += ["", "Campaigns:"]
        lines += [f"  {safe(c['id'])}: {safe(c['status'])}, owner job {safe(c['owner_job'] or 'none')}"
                  + (", accepted" if c["accepted"] else "") for c in view["campaigns"]]
    return "\n".join(lines)


# --- remote-answer -----------------------------------------------------------------------

class ControllingTerminal:
    """The answer and its confirmation come only from /dev/tty, never stdin or argv."""

    def __init__(self, stream):
        self.stream = stream

    def write(self, text):
        self.stream.write(text)
        self.stream.flush()

    def read_line(self, prompt):
        self.write(prompt)
        line = self.stream.readline()
        if not line:
            raise EOFError
        return line.rstrip("\r\n")


def open_terminal() -> ControllingTerminal:
    if os.name == "nt":
        raise Blocked("remote-answer runs on the Linux cluster login node only")
    try:
        return ControllingTerminal(open("/dev/tty", "r+", encoding="utf-8"))
    except OSError:
        raise Blocked("remote-answer needs a controlling terminal (plain SSH or the "
                      "Open OnDemand shell); there is no scripted answer path") from None


def answer_command(store: Store, project: str, question: str, *, env=None,
                   terminal_factory=open_terminal, scheduler=None, err=None) -> int:
    from .project_answers import LOGIN_NODE, answer, check_question_id, clean_answer
    from .project_authorization import project_status
    env = os.environ if env is None else env
    tty = None

    def refuse(message):
        line = "AMAZONIA: " + safe(message).rstrip(".") + ". The answer was not recorded.\n"
        (tty.write if tty else (err or sys.stderr).write)(line)
        return 1

    try:
        if any(env.get(name) for name in JOB_VARIABLES):
            return refuse("remote-answer refuses to run inside a batch job; "
                          "answer from your own login-node terminal")
        check_question_id(question)
        current = project_status(store, project).get("question")
        if not current or current["id"] != question:
            existing = store.get("researcher_answers", question)
            return refuse("This question is already answered." if existing else
                          "No open question with this ID; run amazonia remote-status.")
        tty = terminal_factory()
        tty.write(f"Project {safe(project)}, open question {question}:\n"
                  f"  {safe(current['text'])}\n\nType your answer on one line.\n")
        text = clean_answer(tty.read_line("Answer: "))
        tty.write("\nYour answer (recorded as your own, via the login-node terminal):\n  "
                  + text + "\n\n")
        typed = tty.read_line(f"Type the question ID {question} to record this answer: ")
        if typed.strip() != question:
            return refuse("Confirmation did not match.")
    except EOFError:
        return refuse("No answer or confirmation was typed.")
    except KeyboardInterrupt:
        return refuse("Interrupted.")
    except (Blocked, ValueError, KeyError, OSError) as exc:
        return refuse(str(exc))
    try:
        result = answer(store, project, question, text, scheduler=scheduler, source=LOGIN_NODE)
    except (Blocked, ValueError, KeyError, OSError) as exc:
        return refuse(str(exc))
    owner = result.get("controller") or {}
    tty.write(f"Answer recorded for {question}. Project owner: "
              f"{safe(owner.get('state', 'unknown'))}"
              + (f", job {safe(owner['job_id'])}" if owner.get("job_id") else "") + "\n")
    return 0


# --- command line ------------------------------------------------------------------------

def add_parsers(sub) -> None:
    show = sub.add_parser("remote-status",
                          help="On the cluster login node: show this Remote's projects, read-only")
    show.add_argument("--json", action="store_true")
    reply = sub.add_parser("remote-answer",
                           help="On the cluster login node: answer a project's open question "
                                "at your terminal (never argv or stdin)")
    reply.add_argument("project")
    reply.add_argument("question")
    from . import cluster_sandbox
    cluster_sandbox.add_parsers(sub)
    for p in (show, reply):
        p.add_argument("--state", type=Path, default=None,
                       help="Remote state directory (default: <root>/state of this installation)")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="amazonia")
    add_parsers(parser.add_subparsers(dest="command", required=True))
    return parser


def cli(args) -> int:
    try:
        store = Store(locate_state(args.state))
        if args.command == "cluster-sandbox":
            from . import cluster_sandbox
            return cluster_sandbox.cli(args, store)
        if args.command == "remote-status":
            print(status_text(store, as_json=args.json))
            return 0
        return answer_command(store, args.project, args.question)
    except (Blocked, ValueError, KeyError, OSError) as exc:
        print("AMAZONIA: " + safe(exc), file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("AMAZONIA: interrupted", file=sys.stderr)
        return 130
