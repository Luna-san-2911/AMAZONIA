"""Continue a code_task in its own worktree (R39 F3.4).

A code_task whose task ID already has a worktree and a *different* contract (a new objective
or new options) starts the next run in that same worktree, on top of its current files.
The approval fingerprint still covers exactly the proposal parameters; the contract digest
is computed as before, so an identical contract returns the earlier result unchanged.

Each run keeps its own record: the worker_runs row holds the current run (`run`,
`proposal`, `intent_sha256`: the objective as proposed, before guidance, `objective_sha256`,
`objective_excerpt`, `start`: the worktree digest and Git HEAD when it began) and `history`,
one entry per earlier run (index, proposal, contract, digests, a 200-character excerpt,
status), at most MAX_RUNS - 1 entries. Run 0 of an older release has none of these fields
and reads as run 0 with no proposal. Limit: R38 stored neither the objective text nor its
as-proposed digest, only the digest of the objective with guidance appended, so repeating an
R38 run 0's objective is caught only when that full digest or the contract matches.

Only an approved proposal (`_proposal`) continues; any other caller keeps the R38 refusal
"Existing worker contract differs; choose a new task ID". Continuation is refused, with a
structured error naming the run, when:
- the dispatch is a resume (`_resume`): a resume only ever finishes its own contract;
- the previous run did not complete (executing, unresolved, stalled): reconcile, never replay;
- the objective as proposed, or the contract, equals an earlier run's (A -> B -> A);
- MAX_RUNS runs exist, so the history stays complete for that check;
- the worktree is published or being published, its branch has an upstream, or its HEAD
  moved from the recorded base (R38 published by committing and pushing; no mark exists);
- the worktree or, after a completed run, its record was removed;
- the task is a batch candidate.
- a continued run's protected or approved-test paths differ from the base.
These read-only checks run first in `action_preflight` (`preflight`), so a refused proposal
ends `failed` with nothing run, and again under the worktree lock in run_worker as a
backstop. Preflight also refuses a fresh code_task while another code_task proposal for the
same worktree is executing or needs reconciliation.
"""
from __future__ import annotations

import re
from pathlib import Path

from .coding_checks import snapshot
from .effects import reads, refusal
from .git_worktrees import worktree_key
from .process import read_git
from .storage import Blocked, digest
from .tool_errors import ToolError

HINT = "To continue this work, propose code_task with task_id={} and a new objective."
MAX_RUNS = 51
EXCERPT = 200
_SCOPED = re.compile(r"chat-(.+)-[0-9a-f]{24}")
RECONCILE = ("Reconcile it in the terminal: /resume <proposal ID> in chat continues it if it is resumable "
             "(`amazonia sessions` lists the chats and their proposals); otherwise it cannot be resumed, so "
             "inspect the worktree and use a new task_id. `amazonia code-task accept|abandon <proposal ID>` "
             "settles a stuck run")
TESTS_CHANGED = "test inputs changed since base"


REFUSAL = "code_task_continuation"


def _refused(message, **details):
    """Every refusal here means this proposal's own run never started; `refusal` marks it so
    (outcomes.assess copies it into the receipt and resume_rules.code_checkpoint reads it)."""
    return ToolError("OPERATION_BLOCKED", message, retryable=False,
                     suggested_tools=("action_history", "inspect_status"), refusal=REFUSAL, **details)


def _refuse_abandoned(prior, key):
    """The owner abandoned this run (worker_settle): nothing continues or repeats it."""
    if isinstance(prior, dict) and (prior.get("settlement") or {}).get("decision") == "abandon":
        raise _refused(f"The owner abandoned run {prior.get('run', 0)} on worktree {key}; the worktree is "
                       "kept. Use a new task_id", run=prior.get("run", 0), worktree=key, run_status="abandoned")


def run_parameters(rec, fresh):
    """The dispatched parameters: a code_task also gets its proposal ID and whether it resumes."""
    if rec.get("action") != "code_task":
        return rec["parameters"]
    objective = rec["parameters"].get("objective")
    intent = digest(objective) if isinstance(objective, str) else ""
    return {**rec["parameters"], "_proposal": rec["id"], "_resume": not fresh, "_intent": intent}


def first_run(proposal, intent="", selection=None, autonomy=None):
    """proposal: its ID; intent: the digest of the objective as proposed, before any guidance;
    selection and autonomy: the resolved model and workspace autonomy (preflight compares them)."""
    if not proposal:
        return {}
    return {"proposal": proposal, **({"intent_sha256": intent} if intent else {}),
            "selection": selection, "workspace_autonomy": autonomy}


def before_worktree(store, project, task_id, contract, objective, candidate, resume, fields, inputs):
    """Under the project lock, before prepare_worktree: every continuation check, reads only.

    Returns the next run's record fields (`fields` when it is no continuation). A refusal is a
    no-effect failure (effects.refusal: the Git calls here are audited reads), so the proposal
    ends `failed`, not `needs_reconciliation`. `inputs` is (tests, verification paths, outputs).
    """
    try:
        with reads():
            key = worktree_key(project, task_id)
            prior = store.get("worker_runs", key)
            _refuse_abandoned(prior, key)
            if not prior or prior.get("contract") == contract:
                return fields
            work = store.get("worktrees", key)
            if not work or not Path(work.get("path", "")).is_dir():
                raise _refused(f"Existing worker contract differs and worktree {key} was removed (its run "
                               f"{prior.get('run', 0)} was {prior.get('status')}). " + RECONCILE,
                               run=prior.get("run", 0), worktree=key, run_status="removed")
            return continuation(work, prior, objective, contract, candidate, fields, resume, inputs)
    except ToolError as exc:
        raise refusal(exc) from None
    except Blocked as exc:  # e.g. git output over the limit: still reads only, so a clean failure
        raise refusal(_refused(f"Could not check worktree {worktree_key(project, task_id)} for "
                               f"continuation: {exc}. Inspect the worktree or use a new task_id.",
                               run_status="unchecked")) from None


def still_continuing(store, work, contract, continued):
    """Under the worktree lock: the previous run, or None for a continuation checked before.

    Publication takes only the worktree lock, so the marks and the run are read again here.
    """
    prior = store.get("worker_runs", work["id"])
    current = store.get("worktrees", work["id"]) or work
    same = not prior or prior.get("contract") == contract
    if same and not continued.get("run"):
        return prior
    if (same or prior.get("run", 0) + 1 != continued.get("run") or prior.get("status") != "completed"
            or current.get("published") or current.get("publishing")):
        raise _refused(f"Worktree {work['id']} changed while this run waited for it; " + RECONCILE,
                       worktree=work["id"], run=continued.get("run"), run_status="changed")
    return None


def _published(work, root, use_git=True):
    if work.get("published") or work.get("publishing"):
        return True
    if not use_git:  # preflight runs no process; the lock-held backstop checks Git
        return False
    upstream = read_git(root, "for-each-ref", "--format=%(upstream)", "refs/heads/" + work["branch"])
    return bool(upstream) or read_git(root, "rev-parse", "HEAD") != work["base"]


def _entry(record):
    entry = {"run": record.get("run", 0), "proposal": record.get("proposal", ""),
             "contract": record.get("contract"), "status": record.get("status"),
             "objective_sha256": record.get("objective_sha256")
             or (record.get("task") or {}).get("objective_sha256")}
    if record.get("intent_sha256"):
        entry["intent_sha256"] = record["intent_sha256"]
    if "objective_excerpt" in record:
        entry["objective_excerpt"] = record["objective_excerpt"]
    return entry


def _repeated(key, details, earlier):
    return _refused(f"Run {earlier['run']} on worktree {key} already ran this objective; repeating it "
                    "on top of later runs is refused, even with other options. Propose a new objective "
                    "or a new task_id", **{**details, "repeated_run": earlier["run"]})


def check_next(work, prior, intents, contract=None, use_git=True):
    """The read-only checks before a next run (preflight and, again, under the worktree lock).

    Returns the history the next run will carry; raises a ToolError naming the previous run.
    """
    key, run, status = work["id"], prior.get("run", 0), prior.get("status")
    details = {"run": run, "worktree": key, "run_status": status}
    if status != "completed":
        raise _refused(f"Existing worker contract differs and run {run} on worktree {key} is {status}; "
                       "the worker may have changed files. " + RECONCILE, **details)
    history = [*prior.get("history", []), _entry(prior)]
    intents = {value for value in intents if value}
    earlier = next((row for row in history if (contract and row.get("contract") == contract)
                    or intents & {row.get("intent_sha256"), row.get("objective_sha256")}), None)
    if earlier:
        raise _repeated(key, details, earlier)
    if run + 1 >= MAX_RUNS:
        raise _refused(f"Worktree {key} reached {MAX_RUNS} runs; choose a new task ID", **details)
    if _published(work, Path(work["path"]), use_git):
        raise _refused(f"Existing worker contract differs and worktree {key} was published or its branch "
                       "moved; choose a new task ID", **{**details, "run_status": "published"})
    return history


def preflight(store, p):
    """action_preflight: refuse a continuation before any effect, so its proposal ends `failed`.

    Decided by the objective digest as proposed (`_intent`), since the contract needs run_worker.
    The previous run having the same objective is a repeat unless the previous proposal had the
    very same parameters (then run_worker returns its result). Skipped, so run_worker decides
    under the lock, for a resume, a call without a proposal, no previous run, or a previous run
    without an objective digest (R38 and direct calls store only the full objective's digest).
    """
    intent, proposal = p.get("_intent"), p.get("_proposal")
    if p.get("_resume") or not proposal or not intent:
        return
    key = worktree_key(p["project"], p["task_id"])
    prior = store.get("worker_runs", key)
    _refuse_abandoned(prior, key)
    if not isinstance(prior, dict) or not prior.get("intent_sha256"):
        return
    if prior["intent_sha256"] == intent:
        if _same_contract_inputs(store, p, prior):
            return  # run_worker returns the earlier result (or resumes that very contract)
        raise _repeated(key, {"run": prior.get("run", 0), "worktree": key, "run_status": prior.get("status")},
                        _entry(prior))
    work = store.get("worktrees", key)
    if not work or not Path(work.get("path", "")).is_dir():
        raise _refused(f"Worktree {key} was removed (its run {prior.get('run', 0)} was {prior.get('status')}); "
                       + RECONCILE, run=prior.get("run", 0), worktree=key, run_status="removed")
    check_next(work, prior, {intent}, use_git=False)
    # Changed test inputs are never judged here: only live Git can tell (the owner may have
    # reverted them), so run_worker checks under the lock and still fails cleanly.


def _same_contract_inputs(store, p, prior):
    """True only when every contract input readable without effects matches the previous run:
    the proposal parameters, the resolved model and the workspace autonomy. Unsure is False."""
    earlier = store.get("proposals", prior["proposal"]) if prior.get("proposal") else None
    mine = {k: v for k, v in p.items() if not k.startswith("_")}
    if not earlier or earlier.get("parameters") != mine or "selection" not in prior:
        return False
    from .autonomy import workspace_limits
    from .worker_models import approved_default
    try:
        selection = approved_default(store.root, p.get("model") or None)
        autonomy = workspace_limits(store)[1]
    except (Blocked, ValueError, OSError):
        return False
    return prior["selection"] == selection and prior.get("workspace_autonomy") == autonomy


def continuation(work, prior, objective, contract, candidate, fields, resume, inputs):
    """The fields of the next run's record, or a refusal naming the previous run."""
    key, run, status = work["id"], prior.get("run", 0), prior.get("status")
    details = {"run": run, "worktree": key, "run_status": status}
    if resume:
        raise _refused(f"Existing worker contract differs: run {run} on worktree {key} belongs to "
                       "another proposal; a resume never starts a new run", **details)
    if candidate or not fields.get("proposal"):
        # Batch candidates and calls outside an approved proposal (Remote campaign paths) never continue.
        raise _refused("Existing worker contract differs; choose a new task ID", **details)
    history = check_next(work, prior, {fields.get("intent_sha256"), digest(objective)}, contract)
    root = Path(work["path"])
    tests, paths, outputs = inputs
    if tests:
        from .managed_code import verification_protection
        protected = verification_protection(root, tests, [*paths, *(item["sum_from"] for item in outputs
                                                                    if "sum_from" in item)])
        _refuse_changed(work, run + 1, [name for name in _changed_since_base(root, work["base"])
                                        if protected(name)])
    return {"run": run + 1, **fields, "objective_sha256": digest(objective),
            "objective_excerpt": objective[:EXCERPT], "start": snapshot(root, read_git), "history": history}


def _changed_since_base(root, base):
    """Every path whose content differs from base: staged or not, deleted, untracked or ignored.
    --no-renames lists both sides of a move, so a test moved away still counts as changed."""
    tracked = read_git(root, "diff", "--no-renames", "--name-only", "-z", base, "--")
    untracked = read_git(root, "ls-files", "--others", "-z")
    return sorted({name for name in (tracked + "\0" + untracked).split("\0") if name})


def _refuse_changed(work, run, changed):
    """A continued run never verifies with test inputs an earlier (model) run wrote or changed:
    every protected or approved-test path must equal the recorded base."""
    if changed:
        raise _refused(f"{TESTS_CHANGED} on worktree {work['id']}: {', '.join(changed[:10])}. Approved "
                       "tests cannot verify inputs an earlier run wrote or changed. The owner can revert "
                       "these test changes in the worktree (e.g. git checkout/clean to the base) and propose "
                       "again, continue without approved tests, or use a new task_id", worktree=work["id"],
                       run=run, run_status=TESTS_CHANGED, changed_paths=changed[:50])


def session_key(work, cursor):
    """Run 0 keeps the original Egin checkpoint ID; each later run gets its own."""
    run = cursor.get("run", 0)
    return work["id"] + (f"-r{run}" if run else "")


def carried(cursor):
    """The run fields a completed record keeps."""
    names = ("run", "proposal", "intent_sha256", "selection", "workspace_autonomy", "objective_sha256",
             "objective_excerpt", "start", "history")
    return {name: cursor[name] for name in names if name in cursor}


def with_continuation(record, view, store=None):
    """A code_task receipt names its worktree; a completed, unpublished one ends with how to continue."""
    if record.get("action") != "code_task" or record.get("status") == "pending":
        return view
    out = dict(view)
    result = out.get("result")
    work = result.get("worktree") if isinstance(result, dict) else None
    if isinstance(work, dict) and isinstance(work.get("path"), str):
        out["worktree_path"] = work["path"]
    out.pop("continue_with", None)
    # What a run that did not complete left in its worktree, from Git, so a reply cannot contradict it.
    if store is not None and record.get("status") in {"failed", "needs_reconciliation", "executing"}:
        from .run_facts import worktree_changes
        changes = worktree_changes(store, record)
        if changes:
            out["worktree_changes"] = changes
    current = (store.get("worktrees", work["id"]) if store is not None and isinstance(work, dict)
               and isinstance(work.get("id"), str) else None) or work or {}
    label = _label(store, record)
    if label and record.get("status") == "completed" and not (current.get("published") or current.get("publishing")):
        out["continue_with"] = HINT.format(label)
    return out


def _label(store, record):
    """The task_id the model proposes again to reach the same worktree, or None if none maps back."""
    task_id = (record.get("parameters") or {}).get("task_id", "")
    match = _SCOPED.fullmatch(task_id) if isinstance(task_id, str) else None
    if not match:
        return task_id or None
    from .session_registry import code_task_scope, scoped_code_task_id
    try:
        session = record.get("session", "")
        scope = code_task_scope(store, session) if store is not None else ""
        same = scoped_code_task_id(session, match.group(1), scope) == task_id
    except Exception:  # noqa: BLE001 - no current scope or a label that no longer scopes: no hint
        same = False
    return match.group(1) if same else None


def auto_ran(ran, fingerprint, message):
    """core_tools: the receipt, then the note keys (never overridden by it), then continue_with last."""
    out = {key: value for key, value in ran.items() if key not in {"fingerprint", "message", "continue_with"}}
    out.update(fingerprint=fingerprint, message=message)
    if "continue_with" in ran:
        out["continue_with"] = ran["continue_with"]
    return out
