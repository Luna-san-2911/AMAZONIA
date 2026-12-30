"""investigate_code: Run a batch of read-mostly code investigations."""

from __future__ import annotations

from ...action_defs.definition import ActionDef, Params, ANY_TURN, Memory
from ...action_defs.shared_memory import batch_scope
from ...grant_conditions import free_model_route
from ...action_defs.shared_prepare import selected_model
from ...action_defs.shared_dispatch import investigate
from ...action_defs.shared_preflight import batch_unchanged
from ...action_defs.shared_summary import investigation


CONTRACT = {
    "project": "registered Git project",
    "batch_id": "session-local label",
    "objective": "instead of tasks, give one objective and components for automatic decomposition",
    "components": ["relative scope, up to four independent groups"],
    "max_worker_seconds": "optional shared total, including automatic review, at most 900",
    "acceptance": "only with implementers, requires preflight_tests argv arrays, optional "
    "verification_paths, preflight_timeout, reproduction_test",
    "tasks": [
        {
            "id": "task id",
            "objective": "isolated investigation goal",
            "role": "explorer (default), researcher, performance, infrastructure, tester, "
            "reviewer, or implementer (writable isolated patch with automatic review)",
            "depends_on": ["prerequisite IDs"],
            "seconds": "10-180",
        }
    ],
    "parallel": "1-5",
    "model": "optional pinned model",
}


def summary(p, record):
    return investigation(p, "investigate_code")


def prepare(home, store, parameters, session):
    from ...investigations import prepare_investigation

    return prepare_investigation(store, parameters, session, selected_model(home, store, parameters))


def assess(params, result):
    from ...outcomes import record

    if not params.get("acceptance"):
        return record("investigate_code", [("independent outcome", True, None)])
    summary = result.get("synthesis", {})
    return record("candidate_review", [
        ("batch completed", "completed", result.get("status")),
        ("inspected independent patches", "reviewed", summary.get("review")),
        ("selected candidate", True, bool(summary.get("selected_worktree")))],
        next_step="Review the selected patch, failed tasks and outstanding evidence before publication.")


def recheck(store, record, result):
    from ...investigation_review import summarize
    from ...outcomes import record as outcome_record

    if not (record["parameters"].get("acceptance") and result.get("status") in {"completed", "partial"}):
        return {}
    latest = summarize(store, record["parameters"], result["findings"])
    updates = {"result": {**result, "synthesis": latest}}
    if latest.get("review") == "incomplete_or_stale":
        updates["verification"] = outcome_record("candidate_review", [("current evidence", True, False)],
                                                 next_step="Recheck candidate patches before relying on review.")
    return updates


ACTION = ActionDef(
    name="investigate_code",
    effect_class="local-write",
    never_auto=None,
    grant_condition=free_model_route,
    requested_by=ANY_TURN,
    plan_evidence=True,
    contract=CONTRACT,
    preflight=batch_unchanged,
    dispatch=investigate,
    summary=summary,
    params=Params(
        required=("project", "batch_id"),
        optional=(
            "objective",
            "components",
            "max_worker_seconds",
            "acceptance",
            "tasks",
            "parallel",
            "model",
        ),
        internal=("source_revision",),
    ),
    assess=assess,
    recheck=recheck,
    prepare=prepare,
    memory=Memory(scope=batch_scope),
)
