"""answer_project: Answer an open question of an authorized research project on its Remote."""

from __future__ import annotations

from ...action_defs.definition import ActionDef
from ...action_defs.shared_dispatch import project_directive
from ...action_defs.shared_preflight import host_known


CONTRACT = {
    "host": "registered Remote ID",
    "project": "authorized research project ID",
    "question": "open question ID (q-...) from project status",
    "answer": "the researcher's own answer, 1-4000 characters; unblocks that question, never widens "
    "the grant",
}


ACTION = ActionDef(
    name="answer_project",
    effect_class="cluster",
    never_auto=None,
    contract=CONTRACT,
    preflight=host_known,
    dispatch=project_directive,
)
