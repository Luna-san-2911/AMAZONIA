"""record_method: Record a reusable scientific method."""

from __future__ import annotations

from ...action_defs.definition import ActionDef
from ...effects import require


CONTRACT = {
    "project": "id",
    "method": "id",
    "title": "concise name",
    "scope": "exact organism/ploidy/data applicability description",
    "procedure": "reviewed methodological procedure",
    "limitations": "known biological and software limitations",
    "source_dossier": "approved research dossier ID",
    "review_interval_days": "7-180; 30 default",
    "validation_proposal": "optional completed passing code/test proposal ID; otherwise candidate method",
}


def preflight(home, store, p):
    from ...method_memory import validate_method_request

    require(validate_method_request, store, p)


def dispatch(home, store, action, p):
    from ...method_memory import record_method

    return record_method(store, home.vault.root, **p)


ACTION = ActionDef(
    name="record_method",
    effect_class="self-change",
    never_auto=None,
    contract=CONTRACT,
    preflight=preflight,
    dispatch=dispatch,
)
