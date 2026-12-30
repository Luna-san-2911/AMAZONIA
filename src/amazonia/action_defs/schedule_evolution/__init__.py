"""schedule_evolution: Schedule an experiment under an approved evolution policy."""

from __future__ import annotations

from ...action_defs.definition import ActionDef, Params, ANY_TURN
from ...action_defs.shared_prepare import policy_registered
from ...action_defs.shared_preflight import active_policy
from ...action_defs.shared_summary import evolution_run


CONTRACT = {
    "policy_id": "approved policy ID",
    "task_root": "trusted benchmark root",
    "model": "model",
    "expected_seed_hash": "SHA256",
    "expected_evaluator_hash": "SHA256",
    "timeout": "60–21600 seconds",
}


def summary(p, record):
    return evolution_run(p, record)


def dispatch(home, store, action, p):
    from ...evolution import schedule_experiment

    return schedule_experiment(store, **p)


ACTION = ActionDef(
    name="schedule_evolution",
    effect_class="cost",
    never_auto=None,
    requested_by=ANY_TURN,
    contract=CONTRACT,
    preflight=active_policy("Evolution policy disabled or paused"),
    dispatch=dispatch,
    summary=summary,
    params=Params(
        required=("policy_id", "task_root", "expected_seed_hash", "expected_evaluator_hash"),
        optional=("model", "timeout"),
    ),
    prepare=policy_registered("Approved evolution policy required"),
)
