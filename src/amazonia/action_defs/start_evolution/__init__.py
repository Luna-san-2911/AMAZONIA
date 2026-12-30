"""start_evolution: Start an experiment under an approved evolution policy."""

from __future__ import annotations

from ...action_defs.definition import ActionDef
from ...action_defs.shared_preflight import active_policy


CONTRACT = {
    "policy_id": "approved policy ID",
    "task_root": "trusted local benchmark directory",
    "model": "model identifier",
    "expected_seed_hash": "SHA256 of initial.py",
    "expected_evaluator_hash": "SHA256 of evaluate.py",
    "timeout": "60–21600 seconds",
}


def dispatch(home, store, action, p):
    from ...evolution import launch_experiment

    return launch_experiment(store, **p)


ACTION = ActionDef(
    name="start_evolution",
    effect_class="cost",
    never_auto=None,
    contract=CONTRACT,
    preflight=active_policy("Evolution policy is disabled or paused"),
    dispatch=dispatch,
)
