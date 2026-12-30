"""learn_instinct: Record or retire a verified instinct."""

from __future__ import annotations

from ...action_defs.definition import ActionDef, Params
from ...request_words import asks_to_learn
from ...action_defs.shared_preflight import unchanged


CONTRACT = {
    "operation": "record or retire",
    "project": "known project ID; empty only for explicitly generalized feedback",
    "role": "all, core, code or scout",
    "name": "stable ID",
    "expected_revision": "current revision, or empty for new instinct",
    "trigger": "record only; bounded situation",
    "action": "record only; bounded advisory behavior",
    "source": "record only; verified or feedback",
    "evidence": ["record only; exact same-project verified references, empty for feedback"],
}


def preflight(home, store, p):
    from ...learning import prepare_instinct

    unchanged(prepare_instinct, p, {"evidence_digest"}, "Learning evidence changed after approval", store)


def dispatch(home, store, action, p):
    from ...learning import apply_instinct

    return apply_instinct(home.vault, p)


def prepare(home, store, parameters, session):
    from ...learning import prepare_instinct

    return prepare_instinct(store, parameters)


ACTION = ActionDef(
    name="learn_instinct",
    effect_class="self-change",
    never_auto=None,
    requested_by=asks_to_learn,
    contract=CONTRACT,
    preflight=preflight,
    dispatch=dispatch,
    params=Params(
        required=("operation", "project", "role", "name", "expected_revision"),
        optional=("trigger", "action", "source", "evidence"),
        internal=("evidence_digest",),
    ),
    prepare=prepare,
)
