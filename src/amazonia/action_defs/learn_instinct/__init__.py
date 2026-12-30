"""learn_instinct: Record or retire a verified instinct."""

from __future__ import annotations

from ...action_defs.definition import ActionDef, Params, Untracked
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


def summary(p, record):
    rows = []
    rows += [f"Operation: {p['operation']}; role: {p['role']}",
             f"Scope: {p['project'] or 'GLOBAL (explicitly generalized feedback)'}",
             f"Name: {p['name']}; prior: {p['expected_revision'] or 'new'}"]
    if p["operation"] == "record":
        rows += [f"Trigger: {p['trigger']}", f"Behavior: {p['action']}",
                 f"Source: {p['source']}; evidence: {p['evidence']}"]
    rows.append("Advisory learning only; cannot change permissions or scientific QC.")
    return rows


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
    summary=summary,
    params=Params(
        required=("operation", "project", "role", "name", "expected_revision"),
        optional=("trigger", "action", "source", "evidence"),
        internal=("evidence_digest",),
    ),
    prepare=prepare,
    memory=Untracked("a learned instinct is recorded in its own store, not as a project event"),
)
