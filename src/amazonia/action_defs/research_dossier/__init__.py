"""research_dossier: Build a research dossier from public literature queries."""

from __future__ import annotations

from ...action_defs.definition import ActionDef, Params, ANY_TURN, Memory
from ...action_defs.shared_memory import project_scope
from ...effects import require


CONTRACT = {
    "project": "project ID",
    "question": "biological research question",
    "queries": ["approved public literature queries"],
    "scope": "organism/data/ploidy context",
    "depth": "targeted or deep",
}


def preflight(home, store, p):
    from ...research import dossier_request

    require(lambda: dossier_request(**p))


def dispatch(home, store, action, p):
    from ...research import dossier

    return dossier(store, home.vault.root, **p)


ACTION = ActionDef(
    name="research_dossier",
    effect_class="egress-query",
    never_auto=(
        "writes a vault note and project record from fetched abstracts, which later turns read; "
        "its scope and question are stored unchecked"
    ),
    requested_by=ANY_TURN,
    contract=CONTRACT,
    preflight=preflight,
    dispatch=dispatch,
    params=Params(required=("project", "question", "queries"), optional=("scope", "depth")),
    memory=Memory(scope=project_scope("research_dossier"), event=("research", "collected")),
)
