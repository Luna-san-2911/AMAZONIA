"""record_method: Record a reusable scientific method."""

from __future__ import annotations

from ...action_defs.definition import ActionDef, Params, ANY_TURN, Memory
from ...action_defs.shared_memory import project_scope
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


def prepare(home, store, parameters, session):
    from ...method_memory import validate_method_request

    return validate_method_request(store, parameters)


ACTION = ActionDef(
    name="record_method",
    effect_class="self-change",
    never_auto=None,
    requested_by=ANY_TURN,
    contract=CONTRACT,
    preflight=preflight,
    dispatch=dispatch,
    params=Params(
        required=("project", "method", "title", "scope", "procedure", "limitations", "source_dossier"),
        optional=("review_interval_days", "validation_proposal"),
    ),
    prepare=prepare,
    memory=Memory(scope=project_scope("record_method"), event=("research", "saved")),
)
