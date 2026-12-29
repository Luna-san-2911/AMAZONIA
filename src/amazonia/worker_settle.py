"""Terminal-only `amazonia code-task accept|abandon <proposal ID>`: the owner settles a stuck worker run.

`amazonia code-task restore` (worker_restore) shares this parser and its terminal-only rules.

A code_task whose worker did not finish keeps its proposal `executing` or `needs_reconciliation`,
and its task ID cannot continue. Only the owner decides what that uncertain work is worth:
`accept` takes the worktree as it is (run completed, explicitly unverified, so the task ID
continues); `abandon` marks the run failed and keeps the worktree. A stuck proposal whose worker
never wrote a record (it died first, or was only a probe) has nothing to accept and can only be
abandoned: its proposal ends failed and no worker record is invented. No worker or test runs and no
file in the worktree changes. Only the CLI imports this module: no tool, action or chat command
reaches it.
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

from .storage import Blocked, Store, digest, ident

DECISIONS = ("accept", "abandon")
QUESTIONS = {
    "accept": "Accept the worktree as it is and mark this run completed WITHOUT verification?",
    "abandon": "Abandon this run (marked failed; the worktree is kept, the task ID stops here)?",
}


def add_parsers(sub) -> None:
    parser = sub.add_parser("code-task", help="Settle a stuck coding run from the terminal")
    parser.add_argument("operation", choices=(*DECISIONS, "restore"))
    parser.add_argument("proposal", help="The code_task proposal ID (see amazonia sessions); "
                                         "restore also takes a worktree ID")
    parser.add_argument("--state", type=Path, default=Path.home() / ".amazonia")
    parser.add_argument("--run", type=int, help="restore: the snapshot run number")
    parser.add_argument("--path", help="restore: the worktree file to put back")


def _stuck(store, key, decision):
    """(proposal, work ID, worker record) when this decision applies, else a refusal. Reads only."""
    from .resume_rules import CODE_INTERRUPTED, code_work_id, intact
    if decision not in DECISIONS:
        raise Blocked("Choose accept or abandon")
    rec = store.get("proposals", ident(key))
    if not rec or rec.get("action") != "code_task":
        raise Blocked("Unknown proposal, or not a code_task")
    if not intact(rec):
        raise Blocked("Proposal changed")
    if rec.get("status") not in CODE_INTERRUPTED:
        raise Blocked(f"Only an executing or needs_reconciliation code_task can be settled; {key} is "
                      f"{rec.get('status')}")
    work = code_work_id(rec["parameters"])
    record = store.get("worker_runs", work)
    if not record:
        if decision == "accept":
            raise Blocked(f"Proposal {key} left no worker record on {work}; there is nothing to accept. "
                          "Only abandon applies")
        return rec, work, None  # abandon: the proposal alone is stuck
    owner = record.get("proposal")
    # A record that names its proposal is decisive: a /resume refused with "contract differs" (model
    # or autonomy changed since) must still be settleable. The text only rules out ownerless R38 rows.
    if owner != key if owner else record.get("run") or "contract differs" in str(rec.get("error") or ""):
        raise Blocked(f"Proposal {key} has no worker run of its own on {work}; nothing to settle")
    earlier = (record.get("settlement") or {}).get("decision")
    if earlier and earlier != decision:  # an interrupted settle finishes only as it began
        raise Blocked(f"This run was already settled as {earlier}")
    return rec, work, record


def _accepted(store, work, record):
    """The completed result of an accepted run: what is in the worktree, marked unverified."""
    if record.get("status") == "completed":
        return record["result"]
    from . import change_summary
    from .git_worktrees import git
    tree = store.get("worktrees", work)
    if not tree or not Path(tree.get("path", "")).is_dir():
        raise Blocked("The worktree is unavailable; only abandon applies")
    root = Path(tree["path"])
    return {"worktree": tree, **change_summary.report(store, tree, record),
            "summary": record.get("summary") or "Accepted as is by the owner; the worker did not finish",
            "trace": record.get("trace", ""), "status": git(root, "status", "--short"),
            "preflight": None,
            "verification_status": "owner_accepted", "scientifically_validated": False,
            "development_capture": record.get("capture", "disabled")}


def _close(task, phase, evidence):
    from .task_runtime import advance
    if task and task.get("phase") != "completed":
        advance(task, phase, evidence=evidence)


def _write(store, rec, work, record, decision):
    """Worker record first: if this stops midway, the same command finishes it."""
    from .outcomes import assess
    from .worker_continuation import carried
    settlement = {"decision": decision, "at": time.time(), "proposal": rec["id"]}
    task = (record or {}).get("task")
    if decision == "accept":
        result = _accepted(store, work, record)
        _close(task, "unverified", "owner_accepted")
        store.put("worker_runs", work, {"contract": record["contract"], "status": "completed", "task": task,
                                        "result": result, **carried(record), "settlement": settlement})
        rec.update(status="completed", result=result, completed_at=time.time(), settlement=settlement)
        rec.pop("error", None)
        rec["verification"] = assess(rec, result)
        _close(rec.get("task"), "unverified", "owner_accepted")
    else:
        path = (store.get("worktrees", work) or {}).get("path", "unknown")
        if record:
            _close(task, "blocked", "owner_abandoned")
            store.put("worker_runs", work, {**record, "status": "failed", "settlement": settlement})
            error = Blocked(f"Abandoned by the owner in the terminal; worktree kept at {path}")
        else:
            error = Blocked("Abandoned by the owner in the terminal; no worker run was recorded for it "
                            f"(worktree {path} kept)")
        rec.update(status="failed", error=str(error), failed_at=time.time(), settlement=settlement)
        rec["verification"] = assess(rec, error=error)
        _close(rec.get("task"), "blocked", "owner_abandoned")
    store.put("proposals", rec["id"], rec)
    from .telemetry import report_event
    report_event(store, "action_outcome", rec["id"], status=rec["status"])


def settle(store, key, decision) -> dict:
    """Apply the owner's decision while no worker holds the project or the worktree."""
    from .git_worktrees import work_lock
    rec, work, _ = _stuck(store, key, decision)
    project = ident(rec["parameters"]["project"])
    with work_lock(store, "project-owner-" + digest(project)[:24]):
        with work_lock(store, "worktree-" + digest(work)[:24]):
            with store.transaction("approvals"):
                rec, work, record = _stuck(store, key, decision)  # again: it may have just finished
                _write(store, rec, work, record, decision)
    tree = store.get("worktrees", work) or {}
    return {"proposal": key, "decision": decision, "status": rec["status"], "worktree": work,
            "worktree_path": tree.get("path")}


def _show(store, rec, work, record):
    from .banner_text import clean
    from .git_worktrees import git
    path = (store.get("worktrees", work) or {}).get("path", "")
    print(f"code_task {rec['id']} (chat {clean(rec.get('session'), 60)}): {rec['status']}")
    print(f"Run {record.get('run', 0)}, worker state {clean(record.get('status'), 30)}" if record
          else "No worker record: the run never started or died before it wrote one")
    print("Objective: " + clean(rec["parameters"].get("objective"), 200))
    print("Worktree: " + (path or "unavailable"))
    if path and Path(path).is_dir():
        for line in git(Path(path), "status", "--short").splitlines()[:30]:
            print("  " + clean(line, 160))


def cli(args) -> int:
    """Refuse without a terminal; show the run; settle only after a typed y."""
    if args.operation == "restore":  # a file from a run snapshot (worker_restore)
        from .worker_restore import cli as restore_cli
        return restore_cli(args)
    store = Store(args.state)
    if not (sys.stdin and sys.stdin.isatty()):
        raise Blocked("amazonia code-task needs an interactive terminal")
    _show(store, *_stuck(store, args.proposal, args.operation))
    try:
        answer = input(QUESTIONS[args.operation] + " [y/N] ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        answer = ""
    if answer not in {"y", "yes"}:
        raise Blocked("Nothing settled")
    view = settle(store, args.proposal, args.operation)
    print(f"Settled: {view['proposal']} is {view['status']}. Worktree: {view['worktree_path']}")
    return 0
