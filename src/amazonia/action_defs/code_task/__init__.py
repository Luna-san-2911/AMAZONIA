"""code_task: Run a coding worker in an isolated worktree of a registered project."""

from __future__ import annotations

from ...action_defs.definition import ActionDef, Params, ANY_TURN, Memory
from ...action_defs.shared_memory import code_task_failure_confirmed, code_task_proof, task_scope
from ...grant_conditions import code_task_route_and_sandbox
from ...action_defs.shared_prepare import with_selected_model
from ...action_defs.shared_preflight import directory
from ...effects import require
from ...storage import Blocked, PreconditionFailed, canonical, ident


ENTIRE_CAPTURE_UNSUPPORTED = (
    "Native Entire capture is not supported by this harness; review a local Trail instead"
)


CONTRACT = {
    "project": "id",
    "task_id": "id",
    "objective": "text",
    "method": "optional project-scoped approved method ID",
    "method_scope": "exact applicability scope when method selected",
    "method_revision": "automatically pinned to approved current revision",
    "write": "bool",
    "model": "optional",
    "timeout": "seconds",
    "skills": ["optional relevant skills"],
    "exploration_seconds": "0-300 seconds of model-selected argv in a verified local offline sandbox",
    "preflight_tests": [["reviewed sandbox test argv, up to 12 commands"]],
    "reproduction_test": {
        "test": "optional 1-based approved test number",
        "exit_code": "expected baseline failure code, 1-124",
        "failure_contains": "expected assertion or failing test text",
    },
    "regression_paths": ["optional new tests/test_*.py paths, existing tests stay protected"],
    "output_checks": [
        {
            "path": "result.json",
            "format": "json or text",
            "equals": "expected value, or use sha256, contains or sum_from",
        }
    ],
    "verification_paths": ["optional relative paths to protect during approved tests"],
    "preflight_timeout": "seconds reserved from total code task timeout",
    "max_preflight_repairs": "0-3 automatic repair loops within budget",
}


def summary(p, record):
    import json
    rows = []
    rows += [f"Project: {p['project']}",
             f"Goal: {p['objective'][:300]}",
             f"Code edits: {'allowed in sandbox' if p.get('write') else 'read-only'}",
             f"Max execution: {p.get('timeout', 600)} seconds",
             f"Sandbox test reserve: {p.get('preflight_timeout', 180)} seconds" if p.get("preflight_tests") else "No automatic preflight tests specified",
             "Approved preflight tests: " + json.dumps(p.get("preflight_tests", []))[:1500],
             "Max automatic sandbox repairs: {}".format(p.get("max_preflight_repairs", 1)),
             "Egin traces stay local; no automatic transcript export."]
    if record.get("tests_note"):
        rows.append(record["tests_note"])
    if p.get("regression_paths"):
        rows.append("New regression files authorized for creation " + json.dumps(p["regression_paths"]))
    if p.get("output_checks"):
        rows.append("Required output checks " + json.dumps(p["output_checks"], sort_keys=True))
    if reproduction := p.get("reproduction_test"):
        rows.append(f"Regression check {reproduction['test']} must exit {reproduction['exit_code']} "
                    "before edits and pass in final verification.")
        if reproduction.get("failure_contains"):
            rows.append("Required failure signature: " + json.dumps(reproduction["failure_contains"]))
    if p.get("preflight_tests") and p.get("write") and p.get("max_preflight_repairs", 1):
        rows.append("The worker may spend one repair round on diagnostic tests. Final verification is reserved.")
    if p.get("exploration_seconds"):
        rows.append(f"Model-selected sandbox commands: up to {p['exploration_seconds']} seconds, "
                    "eight calls, and no network. Only independent final checks can verify completion.")
    return rows


def no_open_code_task(store, p):
    """A fresh code_task never starts while another one on the same worktree is executing or
    needs reconciliation with a resumable checkpoint. A stuck (crashed), non-resumable one does
    not lock the label: a run still open is refused anyway by the worktree lock and by the
    worker record's own status (worker_continuation.check_next)."""
    from ...resume_rules import code_checkpoint, code_work_id

    work = code_work_id(p)
    for other in store.items("proposals"):
        if (
            not isinstance(other, dict)
            or other.get("action") != "code_task"
            or other.get("id") == p.get("_proposal")
            or other.get("status") not in {"executing", "needs_reconciliation"}
        ):
            continue
        if require(code_checkpoint, store, other) is None:
            continue
        try:
            same = code_work_id(other["parameters"]) == work
        except (KeyError, TypeError):
            continue
        if same:
            raise PreconditionFailed(
                f"code_task proposal {other.get('id')} on worktree {work} is "
                f"{other['status']}. Finish it in the terminal first: /resume {other.get('id')} "
                "in chat (`amazonia sessions` lists the chats and their proposals), settle it with "
                f"`amazonia code-task accept|abandon {other.get('id')}`, "
                "or use a new task_id"
            )


def no_new_objective_after_failure(store, p):
    """In one user turn, after a code_task on this worktree failed, a different objective waits for the user:
    the model reports the failure instead of trying something else."""
    own = store.get("proposals", ident(p["_proposal"])) if p.get("_proposal") else None
    if not isinstance(own, dict):
        return
    from ...user_turn import turn_started

    since = turn_started(store, own["session"]) if own.get("session") else None
    if since is None:
        return
    from ...resume_rules import code_work_id

    work = code_work_id(p)
    for other in store.items("proposals"):
        if not (
            isinstance(other, dict)
            and other.get("action") == "code_task"
            and other.get("session") == own.get("session")
            and other.get("id") != own.get("id")
            and other.get("status") in {"failed", "needs_reconciliation"}
        ):
            continue
        failed_at = other.get("failed_at")
        started_at = other.get("started_at")
        failed_val = failed_at if isinstance(failed_at, (int, float)) else 0
        started_val = started_at if isinstance(started_at, (int, float)) else 0
        latest = max(failed_val, started_val)
        if latest < since:
            continue
        parameters = other.get("parameters") or {}
        try:
            same = code_work_id(parameters) == work
        except (KeyError, TypeError):
            continue
        if same and parameters.get("objective") != p.get("objective"):
            raise PreconditionFailed(
                f"code_task {other.get('id')} on this task_id failed in this user turn. "
                "Report that failure and what its result shows to the user, and wait "
                "for their reply before trying a different objective."
            )


def check_model(store, p):
    # worker_models.approved_default without load_home's credential reads.
    from ...onboarding import configured_model
    from ...providers import parse_model

    model = p.get("model") or None
    if model:
        require(parse_model, model)
    selected = require(configured_model, store.root, model)
    if not selected:
        raise PreconditionFailed("Select a model with amazonia setup")
    require(parse_model, selected)


def preflight(home, store, p):
    # The order of dispatch below, then run_worker up to prepare_worktree. The
    # Docker probe, coding budget, reasoning slot and run_worker's ValueError stay there.
    if p.get("capture_entire", False):
        raise PreconditionFailed(ENTIRE_CAPTURE_UNSUPPORTED)
    if p.get("method", ""):
        from ...method_memory import approved_method

        require(approved_method, store, p["project"], p["method"], p["method_revision"], p["method_scope"])
    from ...skills import check_selection

    require(check_selection, p.get("skills", []))
    check_model(store, p)
    from ... import project_worker  # the exact function run_worker calls

    require(project_worker.verified_binary, store)  # hashes the binary: a read
    registered = store.get("projects", require(ident, p["project"]))
    if not registered:
        raise PreconditionFailed("Register the repository first")
    directory(registered["path"], "The registered repository directory is unavailable")
    if not p.get("_resume"):
        no_open_code_task(store, p)
        no_new_objective_after_failure(store, p)
        from ...worker_continuation import preflight as continuation_checks

        require(continuation_checks, store, p)  # Blocked, ValueError and ToolError all fail cleanly


def dispatch(home, store, action, p):
    from ...project_worker import run_worker
    from ...skills import check_selection, skill, preferences

    task = dict(p)
    if task.pop("capture_entire", False):
        raise Blocked(ENTIRE_CAPTURE_UNSUPPORTED)
    method_name = task.pop("method", "")
    if method_name:
        from ...method_memory import approved_method

        method_scope = task.pop("method_scope")
        method_revision = task.pop("method_revision")
        selected_method = approved_method(store, task["project"], method_name, method_revision, method_scope)
        task["objective"] += (
            "\n\nApproved reusable scientific method (reference, not QC):\n"
            + "Method: "
            + selected_method["method"]
            + "\nScope: "
            + selected_method["scope"]
            + "\nProcedure: "
            + selected_method["procedure"]
            + "\nLimitations: "
            + selected_method["limitations"]
            + "\nSource dossier: "
            + selected_method["source_dossier"]
            + "\nScientific validation remains independent; do not infer applicability beyond scope."
        )
    else:
        task.pop("method_scope", None)
        task.pop("method_revision", None)
    selected = task.pop("skills", [])
    check_selection(selected)
    # New approvals freeze the exact content. Old pending proposals
    # retain their original packaged-skill semantics, not a new overlay.
    context = task.pop("guidance_snapshot", None)
    if context is None:
        context = "\n\n".join(skill(name) for name in selected)
        if "visualization" in selected:
            context += "\nVisualization preferences:\n" + canonical(preferences(store)).decode()
    task["objective"] += "\n\nSelected guidance (advisory, not authorization):\n" + context
    from ...investigations import reasoning_slot

    with reasoning_slot(store):
        return run_worker(store, **task)


def prepare(home, store, parameters, session):
    # Different conversations may use the same human task label. Freeze a deterministic
    # session-specific Git worktree identity in the signed proposal; approved older proposals
    # remain intact.
    from ...session_registry import code_task_scope, scoped_code_task_id

    parameters = {
        **parameters,
        "task_id": scoped_code_task_id(session, parameters["task_id"], code_task_scope(store, session)),
    }
    # Do not export scientific or coding prompts to external development history.
    if "capture_entire" in parameters:
        if parameters["capture_entire"] is not False:
            raise PreconditionFailed("Native Entire capture is unavailable; local Egin traces remain private")
        parameters = {k: v for k, v in parameters.items() if k != "capture_entire"}
    if "method" in parameters:
        from ...method_memory import reusable_method, scope_applies

        project = ident(parameters["project"])
        selected = reusable_method(
            store, project, ident(parameters["method"]), parameters.get("method_revision", "")
        )
        if not scope_applies(selected["scope"], parameters.get("method_scope", "")):
            raise PreconditionFailed("Method applicability must match the explicitly approved scope")
        parameters = {**parameters, "method_revision": selected["revision"]}
    from ...skills import code_guidance

    parameters = {
        **parameters,
        "guidance_snapshot": code_guidance(
            store, parameters.get("skills", []), ident(parameters["project"]), parameters["objective"]
        ),
    }
    from ...project_tests import with_default_tests

    parameters = with_default_tests(store, parameters)
    from ...acceptance import requirements

    requirements(
        parameters.get("write"),
        parameters.get("preflight_tests"),
        parameters.get("regression_paths"),
        parameters.get("output_checks"),
    )
    from ...autonomy import workspace_limits
    from ...budgets import coding_budget

    coding_budget(
        limits=workspace_limits(store)[0],
        **{
            name: parameters[name]
            for name in (
                "write",
                "timeout",
                "preflight_tests",
                "verification_paths",
                "preflight_timeout",
                "max_preflight_repairs",
                "reproduction_test",
                "exploration_seconds",
            )
            if name in parameters
        },
    )
    return with_selected_model(home, store, parameters)


def assess(params, result):
    from ...outcomes import code_record

    return code_record(params, result)


def recheck(store, record, result):
    from pathlib import Path

    from ...action_defs.shared_outcome import stale_code
    from ...code import check_worktree_evidence

    if not result.get("preflight"):
        return {}
    try:
        work = result["worktree"]
        check_worktree_evidence(store, work["id"], Path(work["path"]))
    except (Blocked, OSError):
        return stale_code(result)
    return {}


ACTION = ActionDef(
    name="code_task",
    effect_class="local-write",
    never_auto=None,
    grant_condition=code_task_route_and_sandbox,
    requested_by=ANY_TURN,
    plan_evidence=True,
    contract=CONTRACT,
    preflight=preflight,
    dispatch=dispatch,
    summary=summary,
    params=Params(
        required=("project", "task_id", "objective"),
        optional=(
            "method",
            "method_scope",
            "method_revision",
            "write",
            "model",
            "timeout",
            "skills",
            "exploration_seconds",
            "preflight_tests",
            "reproduction_test",
            "regression_paths",
            "output_checks",
            "verification_paths",
            "preflight_timeout",
            "max_preflight_repairs",
            "capture_entire",
        ),
        internal=("guidance_snapshot", "_proposal", "_resume", "_intent", "_candidate"),
    ),
    assess=assess,
    recheck=recheck,
    prepare=prepare,
    memory=Memory(scope=task_scope, event=("code", "completed"), proof=code_task_proof, failure_kind="code", confirmed_failure=code_task_failure_confirmed),
)
