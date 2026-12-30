"""investigate_dossier: Run a batch of evidence investigations on an approved dossier."""

from __future__ import annotations

from ...action_defs.definition import ActionDef, Params, ANY_TURN, Memory
from ...action_defs.shared_memory import batch_scope
from ...action_defs.shared_prepare import selected_model
from ...action_defs.shared_dispatch import investigate
from ...action_defs.shared_preflight import batch_unchanged
from ...action_defs.shared_summary import investigation


CONTRACT = {
    "project": "owning project",
    "dossier_id": "approved dossier ID",
    "batch_id": "session-local label",
    "parallel": "1-5",
    "model": "optional pinned model",
    "include_abstracts": "bool, default false",
    "tasks": [
        {
            "id": "task ID",
            "objective": "read-only evidence question",
            "role": "researcher, reviewer or scientific_reviewer",
            "depends_on": ["prerequisite IDs"],
            "seconds": "10-180",
        }
    ],
}


def summary(p, record):
    return investigation(p, "investigate_dossier")


def prepare(home, store, parameters, session):
    from ...investigations import prepare_investigation

    return prepare_investigation(
        store, parameters, session, selected_model(home, store, parameters), scientific=True
    )


ACTION = ActionDef(
    name="investigate_dossier",
    effect_class="egress-query",
    never_auto=("starts a model worker on the dossier (route may be paid or cloud) and records its findings"),
    requested_by=ANY_TURN,
    contract=CONTRACT,
    preflight=batch_unchanged,
    dispatch=investigate,
    summary=summary,
    params=Params(
        required=("project", "dossier_id", "batch_id", "tasks"),
        optional=("parallel", "model", "include_abstracts", "max_worker_seconds"),
        internal=("evidence_digest",),
    ),
    prepare=prepare,
    memory=Memory(scope=batch_scope),
)
