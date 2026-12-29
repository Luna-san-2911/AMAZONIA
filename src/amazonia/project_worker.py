"""One bounded Egin coding owner per registered project.

The model can inspect and edit scoped files and spend an approved check round.
The runtime owns final tests, walltime, worktree locking and result receipts.
"""
from __future__ import annotations

import json
from math import ceil
import time
from pathlib import Path
from uuid import uuid4
from typing import Literal

from .diagnostic_process import Diagnostic
from .investigation_plan import Candidate, cancelled
from .code import validate_preflight
from .egin_runtime import EginSession, verified_binary
from .managed_code import (approved_test, exploration_endpoint, offline_test, test_runtime_available,
                           verification_digest, verification_protection, worker_tools)
from .git_worktrees import git, prepare_worktree, work_lock
from .remote_config import is_remote
from .storage import Blocked, Store, digest, ident, write_json
from .telemetry import report_event
from .worker_models import approved_default
from .worker_continuation import before_worktree, carried, first_run, session_key, still_continuing
from .acceptance import requirements, scoped_protection
from .worker_recovery import confirmed_check, worker_turn
from .worker_sandbox import refuse_exploration, sandbox_note
from .budgets import coding_budget
from . import change_summary
from .coding_checks import independent_check, matches_failure, require_current, snapshot, test_round
from .task_runtime import advance, next_step, task_state


def _agent(store, root, work, evidence, selection, write, budget, protected, baseline, cursor, endpoint):
    tests, exploration, repairs = budget.tests, budget.exploration, budget.repairs
    test_rounds = budget.rounds
    per_round = budget.test_seconds / test_rounds
    cursor.setdefault("experiments", 0)
    cursor.setdefault("exploration_left", exploration)
    caps = cursor.get("limits") or {"experiments": 8, "experiment_seconds": 40}
    experiments_max, experiment_seconds = caps["experiments"], caps["experiment_seconds"]

    process = Diagnostic()

    def diagnostic_process(operation: Literal["start", "poll", "send", "eof", "cancel", "lsp"],
                           argv: list[str] | None = None, offset: int = 0, text: str = "",
                           message: dict | None = None) -> dict:
        """One offline background process per turn. Poll output by byte offset. Send stdin or framed LSP JSON-RPC."""
        if operation != "start":
            return process.control(operation, offset, text, message)
        if not argv or process.running is not None:
            raise ValueError("Provide one diagnostic command per turn")
        command = validate_preflight([argv])[0]
        seconds = min(cursor["exploration_left"], max(90, experiment_seconds),
                      int(cursor["coding_deadline"] - time.monotonic()) - 5)
        if seconds < 1 or cursor["experiments"] >= experiments_max:
            return {"status": "exploration_budget_exhausted"}
        cursor["experiments"] += 1
        cursor["exploration_left"] -= seconds
        store.put("worker_runs", work["id"], cursor)
        path = evidence / ("interactive-" + uuid4().hex + ".json")
        return process.start(lambda client: offline_test(
            store, root, command, timeout=seconds, limit=256_000, endpoint=endpoint, interactive=client),
            path, command, seconds)

    def run_experiment(argv: list[str]) -> dict:
        """Run model-selected argv on a disposable offline copy. Observations do not count as acceptance tests."""
        if not argv:
            raise ValueError("Provide a nonempty command argv")
        command = validate_preflight([argv])[0]
        left = min(cursor["exploration_left"], experiment_seconds,
                   int(cursor["coding_deadline"] - time.monotonic()) - 5)
        if left < 1 or cursor["experiments"] >= experiments_max:
            return {"status": "exploration_budget_exhausted"}
        cursor["experiments"] += 1
        store.put("worker_runs", work["id"], {**cursor, "exploration_left": cursor["exploration_left"] - left})
        intent = evidence / ("experiment-" + uuid4().hex + ".json")
        write_json(intent, {"status": "started", "argv": command, "timeout_seconds": left})
        experiment_start = time.monotonic()
        try:
            result = offline_test(store, root, command, timeout=left, limit=256_000, endpoint=endpoint)
        except (Blocked, OSError) as exc:
            write_json(intent, {"status": "unconfirmed", "argv": command, "failure": type(exc).__name__})
            raise
        finally:
            spent = ceil(time.monotonic() - experiment_start)
            cursor["exploration_left"] = max(0, cursor["exploration_left"] - spent)
        observation = {"status": "exploratory", "exit_code": result.code,
                       "stdout": result.stdout[-4000:], "stderr": result.stderr[-4000:]}
        write_json(intent, {**observation, "argv": command})
        return observation

    def check_approved_tests() -> dict:
        """Spend one approved test round on early feedback, leaving final verification to the harness."""
        if cursor.get("diagnostic_used") or cursor["used"] >= test_rounds - 1:
            return {"status": "reserved_for_final_verification"}
        end = min(cursor["coding_deadline"] - 5, time.monotonic() + per_round)
        if end - time.monotonic() < 2:
            return {"status": "insufficient_diagnostic_time"}
        if verification_digest(root, protected) != baseline:
            raise Blocked("Protected verification inputs changed before diagnostic tests")
        cursor["used"] += 1
        cursor["diagnostic_used"] = True
        store.put("worker_runs", work["id"], cursor)
        checks = test_round(approved_test, store, root, tests, end)
        if verification_digest(root, protected) != baseline:
            raise Blocked("Protected verification inputs changed during diagnostic tests")
        diagnostic = {"status": "diagnostic", "checks": checks,
                      "verification_sha256": baseline}
        write_json(evidence / ("diagnostic-" + uuid4().hex + ".json"), diagnostic)
        return diagnostic

    capabilities = worker_tools(root, write, protected=protected, journal=evidence / "edits")
    instructions = ("Work only in the approved Git worktree. The runtime runs the approved tests. "
                    "Use search_code and read_code_range for targeted inspection and edit_code for exact changes. "
                    "Preserve protected test and runner inputs when the task includes verification.")
    if exploration:
        capabilities.extend([run_experiment, diagnostic_process])
        instructions += (" Use run_experiment for model-selected commands when useful. Commands run on a "
                         "disposable offline copy and their results are diagnostic evidence only.")
        if cursor.get("autonomy"):
            instructions += (" Workspace autonomy is granted: try hypotheses freely with run_experiment, "
                             "reproduce the failure before editing, then rerun it after each edit. Finish "
                             "only when your own experiment shows the fix works, or report what still fails. "
                             "Read files with read_code_range, not with shell commands, to save steps.")
    if tests and write and repairs:
        capabilities.append(check_approved_tests)
        instructions += (" You may spend one of the approved check rounds on early diagnostic feedback "
                         "with check_approved_tests. The harness reserves an independent final test round.")
    if cursor.get("regressions") or cursor.get("outputs"):
        instructions += " Required new regression files and output checks: " + json.dumps(
            [cursor["regressions"], cursor["outputs"]])
    agent = EginSession(store, session_key(work, cursor), selection, instructions, capabilities)
    if cursor.get("autonomy"):
        agent.autonomous_steps = 60
    if cursor.get("batch"):
        agent.cancelled = lambda: cancelled(store, cursor["batch"])
    agent.diagnostic = process
    agent.local_session = not is_remote(store)
    return agent


def _reproduce(store, work, evidence, budget, cursor, deadline, prompt):
    root = Path(work["path"])
    reproduction, tests = budget.reproduction, budget.tests
    per_round = budget.test_seconds / budget.rounds
    if (git(root, "rev-parse", "HEAD") != work["base"]
            or git(root, "status", "--porcelain")):
        raise Blocked("Regression reproduction requires a clean worktree at its recorded base")
    initial_sha = verification_digest(root)
    argv = tests[reproduction["test"] - 1]
    end = min(deadline, time.monotonic() + per_round)
    cursor["used"] += 1
    check = test_round(approved_test, store, root, [argv], end)[0]
    unchanged = verification_digest(root) == initial_sha and git(root, "rev-parse", "HEAD") == work["base"]
    reproduced = unchanged and matches_failure(check, reproduction)
    path = evidence / (f"reproduction-r{cursor['run']}.json" if cursor.get("run") else "reproduction.json")
    reproduction_receipt = {"reproduced": reproduced, "check": check,
                            "expected_exit_code": reproduction["exit_code"],
                            "worktree_sha256": initial_sha, "worktree_unchanged": unchanged,
                            "git_head": work["base"], "evidence": str(path)}
    cursor["reproduction"] = reproduction_receipt
    write_json(path, reproduction_receipt)
    if not unchanged:
        raise Blocked("Worktree changed during reproduction; evidence saved at " + str(path))
    if not reproduced:
        observed = check.get("error") or f"exit code {check.get('exit_code')}"
        raise Blocked(f"Regression was not reproduced ({observed}); evidence saved at {path}")
    prompt += (f"\n\nApproved regression check {reproduction['test']} reproduced the failure "
               f"before edits (exit code {check['exit_code']}). Output:\n"
               + check["stdout"] + "\n" + check["stderr"])
    return prompt


def _capture(store, project, work, evidence, response):
    trace = evidence / ("turn-" + uuid4().hex + ".json")
    write_json(trace, {"events": response["turn_events"], "stats": response["stats"]})
    from .entire_capture import emit_turn
    capture = "disabled"
    try:
        receipt = emit_turn(store, project, work, work["id"])
        capture = ("disabled" if receipt["status"] == "off" else receipt["status"])
    except (Blocked, OSError):
        # Entire is optional evidence, never reason to replay work.
        capture = "needs_reconciliation"
        store.put("entire_capture_warnings", work["id"],
                  {"status": capture})
    return {"summary": response["text"][-12000:], "trace": str(trace), "capture": capture}


def _complete(store, work, cursor, receipt, started):
    root = Path(work["path"])
    # What changed comes ahead of the model-written summary it may contradict.
    result = {"worktree": work, **change_summary.report(store, work, cursor), "summary": cursor["summary"],
              "trace": cursor["trace"], "status": git(root, "status", "--short"),
              "preflight": receipt,
              "verification_status": "checks_passed" if receipt else "checks_not_configured",
              "scientifically_validated": False,
              "development_capture": cursor["capture"]}
    if cursor.get("reproduction"):
        result["reproduction"] = cursor["reproduction"]
    task = dict(cursor["task"])
    advance(task, "completed" if receipt else "unverified",
            evidence=receipt["evidence"] if receipt else cursor["trace"],
            satisfied=["approved_tests"] if receipt else [])
    store.put("worker_runs", work["id"], {"contract": cursor["contract"], "status": "completed",
                                         "task": task, "result": result, **carried(cursor)})
    report_event(store, "code_task", work["id"], status="completed",
                 metrics={"elapsed_seconds": round(time.monotonic() - started, 4)})
    return result


def _repair_prompt(store, work, cursor, budget, receipt, index):
    phase = next_step(cursor["task"], passed=False, infrastructure_failure=receipt["infrastructure_failure"],
                      remaining=min(budget.rounds - cursor["used"], budget.repairs - index))
    advance(cursor["task"], phase, evidence=receipt["evidence"])
    report_event(store, "task_transition", work["id"], status=phase,
                 metrics={"round": index, "remaining": budget.rounds - cursor["used"]})
    if receipt["infrastructure_failure"]:
        raise Blocked("Independent test infrastructure failed; evidence preserved")
    if phase == "blocked":
        raise Blocked("Sandbox preflight failed after bounded repair attempts; evidence preserved")
    return ("The independently run approved tests failed. Correct only the authorized "
            "code. Do not change objectives or tests to hide failures. Evidence:\n"
            + json.dumps(receipt["checks"] + receipt["artifacts"])[-12000:])


def _execute(store, work, evidence, selection, write, budget, protected, cursor, endpoint, prompt, started,
             recovered=None, resume=False):
    root = Path(work["path"])
    deadline = started + min(budget.timeout, cursor["expires"] - time.time())
    baseline = cursor["baseline"]
    agent = _agent(store, root, work, evidence, selection, write, budget, protected, baseline, cursor, endpoint)
    if recovered:
        prompt = _repair_prompt(store, work, cursor, budget, recovered, cursor["index"])
        cursor["index"] += 1
    elif cursor["status"] == "ready_to_verify":
        if (deadline - time.monotonic() < 1 or snapshot(root, git) != cursor["candidate"]
                or cursor["used"] >= budget.rounds):
            raise Blocked("Verification checkpoint expired or changed; reconcile")
        report_event(store, "recovery", work["id"], status="resume_verification")
    elif budget.reproduction and cursor["status"] != "model_turn":
        prompt = _reproduce(store, work, evidence, budget, cursor, deadline, prompt)
    for index in range(cursor["index"], budget.repairs + 1):
        if cursor["status"] != "ready_to_verify":
            coding = int(deadline - time.monotonic()) - budget.reserve(cursor["used"], index)
            if coding < 1:
                raise Blocked("Worker time budget exhausted")
            turn_timeout = min(coding, 90 if index else coding)
            advance(cursor["task"], "acting")
            cursor["index"] = index
            cursor["coding_deadline"] = time.monotonic() + turn_timeout
            try:
                response = worker_turn(store, work["id"], cursor, agent, prompt, turn_timeout,
                                       checkpoint_key=session_key(work, cursor), renew=resume)
            finally:
                agent.diagnostic.close()
            cursor.update(_capture(store, work.get("project", cursor["project"]), work, evidence, response))
            if not budget.tests:
                return _complete(store, work, cursor, None, started)
            advance(cursor["task"], "verifying")
            cursor.update(status="ready_to_verify", candidate=snapshot(root, git))
            store.put("worker_runs", work["id"], cursor)
        if cursor.get("batch") and cancelled(store, cursor["batch"]):
            raise Blocked("Cancelled before independent verification")
        # Commit intent before launching any command. An uncertain test is never replayed.
        cursor.update(status="checking", used=cursor["used"] + 1, attempt=uuid4().hex)
        store.put("worker_runs", work["id"], cursor)
        end = min(deadline, time.monotonic() + budget.test_seconds / budget.rounds)
        receipt = independent_check(store, work, root, evidence, budget, index, end, protected,
                                    baseline, cursor.get("reproduction"), git, approved_test,
                                    attempt=cursor["attempt"], regressions=cursor.get("regressions", []),
                                    outputs=cursor.get("outputs", []))
        if receipt["passed"]:
            return _complete(store, work, cursor, receipt, started)
        if cursor.get("autonomy"):
            from .autonomy import stop_if_stalled
            stop_if_stalled(store, work["id"], cursor, receipt, index, budget.rounds)
        prompt = _repair_prompt(store, work, cursor, budget, receipt, index)
        agent = _agent(store, root, work, evidence, selection, write, budget, protected, baseline, cursor, endpoint)
    raise Blocked("Sandbox preflight failed after bounded repair attempts; evidence preserved")


def run_worker(store: Store, *, project: str, task_id: str, objective: str,
               write: bool = False, model: str = "", timeout: int = 600,
               preflight_tests=None, preflight_timeout: int = 180,
               max_preflight_repairs: int = 1, verification_paths=None, exploration_seconds: int = 0,
               reproduction_test=None, regression_paths=None, output_checks=None, _candidate=None,
               _proposal="", _resume=False, _intent=""):
    """Run one approved objective; separate projects may progress independently."""
    project, task_id = ident(project), ident(task_id)
    if (not isinstance(objective, str) or not objective.strip() or len(objective) > 40000
            or type(write) is not bool or type(timeout) is not int or not 1 <= timeout <= 3600):
        raise ValueError("Invalid bounded coding task")
    from .autonomy import workspace_limits
    limits, autonomy = workspace_limits(store)
    budget = coding_budget(write=write, timeout=timeout, preflight_tests=preflight_tests,
                           preflight_timeout=preflight_timeout, max_preflight_repairs=max_preflight_repairs,
                           verification_paths=verification_paths, exploration_seconds=exploration_seconds,
                           reproduction_test=reproduction_test, limits=limits)
    tests, paths, repairs = budget.tests, budget.paths, budget.repairs
    exploration, reproduction = budget.exploration, budget.reproduction
    regressions, outputs = requirements(write, tests, regression_paths, output_checks)
    selection = approved_default(store.root, model or None)
    verified_binary(store)
    endpoint = exploration_endpoint(store) if exploration else None
    if exploration and not endpoint:
        refuse_exploration(_resume)
    if tests and not test_runtime_available(store):
        raise Blocked("Approved tests need an isolated runtime; configure sandbox before execution")
    started = time.monotonic()
    fields = [project, task_id, objective, write, selection, timeout, tests, preflight_timeout, repairs]
    if paths:
        fields.append(paths)
    if exploration:
        fields.append({"exploration_seconds": exploration})
    if reproduction:
        fields.append({"reproduction_test": reproduction})
    if regressions or outputs:
        fields.append({"regression_paths": regressions, "output_checks": outputs})
    if autonomy:
        # Supervised contracts keep their previous digests unchanged.
        fields.append({"workspace_autonomy": autonomy})
    owner = project
    if _candidate is not None:
        if not isinstance(_candidate, Candidate) or not task_id.startswith("candidate-"):
            raise Blocked("Invalid batch scope")
        fields.append([_candidate.batch, _candidate.revision])
        owner = [project, task_id]
    contract = digest(fields)
    with work_lock(store, "project-owner-" + digest(owner)[:24]):
        continued = before_worktree(store, project, task_id, contract, objective, _candidate, _resume,
                                    first_run(_proposal, _intent, selection, autonomy), (tests, paths, outputs))
        work = prepare_worktree(store, project, task_id)
        if _candidate and (work["base"] != _candidate.revision
                           or git(Path(work["path"]), "rev-parse", "HEAD") != _candidate.revision):
            raise Blocked("Candidate differs from the approved base")
        root = Path(work["path"])
        evidence = store.root / "code_runs" / work["id"]
        evidence.mkdir(parents=True, exist_ok=True)
        with work_lock(store, "worktree-" + digest(work["id"])[:24]):
            prior = still_continuing(store, work, contract, continued)  # None: a new objective continues here
            if prior and prior.get("status") == "completed":
                result = prior["result"]
                if tests:
                    require_current(root, result.get("preflight"), git)
                    require_current(root, store.get("worktree_checks", work["id"]), git)
                return result
            recovered = None
            if prior and prior.get("status") == "checking":
                recovered = confirmed_check(store, work, prior, budget, git)
                if recovered["passed"]:
                    return _complete(store, work, prior, recovered, started)
            if prior and not recovered and prior.get("status") not in {"ready_to_verify", "model_turn"}:
                raise Blocked("Existing worker attempt is unresolved; inspect checkpoints and reconcile")
            sources = [item["sum_from"] for item in outputs if "sum_from" in item]
            protected = verification_protection(root, tests, paths + sources) if tests else None
            if regressions:
                protected = scoped_protection(root, protected, regressions, new=not prior)
            cursor = prior or {"contract": contract, "status": "running", "project": project, **continued,
                               "regressions": regressions, "outputs": outputs,
                               "used": 0, "index": 0, "expires": time.time() + timeout - (time.monotonic() - started),
                               "baseline": verification_digest(root, protected) if protected else None,
                               **({"autonomy": autonomy, "limits": {"experiments": limits.experiments,
                                   "experiment_seconds": limits.experiment_seconds}} if autonomy else {}),
                               "task": task_state(objective, constraints={"contract": contract, "rounds": budget.rounds},
                                                  criteria=["approved_tests"] if tests else ["verification"])}
            if _candidate:
                cursor["batch"] = _candidate.batch
                cursor["expires"] = min(cursor["expires"], _candidate.deadline)
                if not prior and git(root, "status", "--porcelain"):
                    raise Blocked("Unexpected changes before candidate execution")
            if _resume and cursor["status"] == "model_turn":  # owner /resume: one bounded slice
                cursor["expires"] = time.time() + timeout
            elif not prior:
                change_summary.begin(store, work, cursor, objective, tests)
            store.put("worker_runs", work["id"], cursor)
            try:
                return _execute(store, work, evidence, selection, write, budget, protected,
                                cursor, endpoint, objective + sandbox_note(store, budget, write),
                                started, recovered, _resume)
            except (Blocked, OSError, ValueError, TypeError):
                record = store.get("worker_runs", work["id"])
                if record["status"] == "model_turn":
                    state = store.get("egin_sessions", session_key(work, record), {})
                    if state.get("worker_turn_id") != record.get("turn_id"):
                        record["status"] = "unresolved"
                check = store.get("worktree_checks", work["id"], {})
                if (record["status"] == "checking" and check.get("attempt") == record.get("attempt")
                        and check.get("passed")):
                    # The next resume verifies the full receipt before finalization.
                    raise
                if record["status"] not in {"completed", "ready_to_verify", "model_turn", "stalled"}:
                    record.update(status="unresolved", task=cursor["task"])
                    advance(record["task"], "blocked")
                    if cursor.get("reproduction"):
                        record["reproduction_evidence"] = cursor["reproduction"]["evidence"]
                    store.put("worker_runs", work["id"], record)
                report_event(store, "code_task", work["id"], status="failed",
                             metrics={"elapsed_seconds": round(time.monotonic() - started, 4)})
                raise
