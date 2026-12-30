"""evaluate_learning_update: Evaluate a learning update candidate on reviewed cases."""

from __future__ import annotations

from ...action_defs.definition import ActionDef, Params, ANY_TURN
from ...action_defs.shared_preflight import unchanged


CONTRACT = {
    "update": "immutable candidate ID",
    "model": "configured provider:model",
    "timeout": "30-600 seconds; at most 24 model steps",
    "cases": [
        {
            "prompt": "synthetic decision task",
            "expected": "independently reviewed short exact answer",
            "held_out": "bool; 3-6 cases, include both kinds",
        }
    ],
}


def summary(p, record):
    rows = []
    rows += [f"Update: {p['update']}", f"Model: {p['model']}",
             f"Walltime: {p['timeout']} seconds; at most {4 * len(p['cases'])} model steps",
             "Paired synthetic evaluation. Review the complete independent expected answers with details.",
             "No real tools, HPC effects, monetary ceiling guarantee or scientific acceptance."]
    return rows


def preflight(home, store, p):
    from ...learning_assets import prepare_evaluation

    unchanged(
        prepare_evaluation, p, {"candidate_sha256", "case_digest"}, "Evaluation changed after approval", store
    )


def dispatch(home, store, action, p):
    from ...learning_assets import evaluate_update

    return evaluate_update(store, p)


def prepare(home, store, parameters, session):
    from ...learning_assets import prepare_evaluation

    return prepare_evaluation(store, parameters)


def assess(params, result):
    from ...outcomes import record

    return record("paired_learning", [("no regressions", 0, result.get("regressions")),
                  ("held-out improvement", True, bool(result.get("held_out_gains"))),
                  ("paired evaluation", True, result.get("passed"))])


ACTION = ActionDef(
    name="evaluate_learning_update",
    effect_class="cost",
    never_auto=None,
    requested_by=ANY_TURN,
    contract=CONTRACT,
    preflight=preflight,
    dispatch=dispatch,
    summary=summary,
    params=Params(
        required=("update", "model", "timeout", "cases"), internal=("candidate_sha256", "case_digest")
    ),
    assess=assess,
    prepare=prepare,
)
