"""investigate_dossier: Run a batch of evidence investigations on an approved dossier."""

from __future__ import annotations

from ...action_defs.definition import ActionDef
from ...action_defs.shared_dispatch import investigate
from ...action_defs.shared_preflight import batch_unchanged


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


ACTION = ActionDef(
    name="investigate_dossier",
    effect_class="egress-query",
    never_auto=("starts a model worker on the dossier (route may be paid or cloud) and records its findings"),
    contract=CONTRACT,
    preflight=batch_unchanged,
    dispatch=investigate,
)
