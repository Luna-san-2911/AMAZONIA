"""literature_search_plan: Run one bounded literature search plan and store its dossier."""

from __future__ import annotations

from ...action_defs.definition import ActionDef, Params, ANY_TURN, Memory
from ...action_defs.shared_memory import project_scope
from ...effects import require
from ...storage import PreconditionFailed


CONTRACT = {
    "project": "registered project ID",
    "question": "research question, at most 4000 characters",
    "plan": {
        "queries": "1-12 search phrases of at most 500 characters",
        "sources": "optional, from openalex, semantic_scholar, pubmed, europepmc, arxiv, crossref",
        "per_source_limit": "1-50, default 20",
        "snowball_rounds": "0-2, default 0",
        "snowball_seeds": "1-20, default 10",
        "max_records": "1-400, default 200",
    },
    "example": {
        "project": "demo",
        "question": "Does X affect Y?",
        "plan": {"queries": ["X Y"], "sources": ["openalex", "pubmed"], "snowball_rounds": 1},
    },
}


def preflight(home, store, p):
    # No network: bounds, then the registered project. The plan's own validation is shared with
    # research.literature_dossier_request, which the effect phase repeats.
    from ...research import literature_dossier_request

    if set(p) != {"project", "question", "plan"}:
        raise PreconditionFailed("Parameters must be exactly project, question and plan")
    require(literature_dossier_request, **p)
    if not store.get("projects", p["project"]):
        raise PreconditionFailed("Unknown registered project")


def dispatch(home, store, action, p):
    from ...research import literature_dossier

    # Only these three reach the search: fetch and config never come from parameters.
    return literature_dossier(
        store, home.vault.root, project=p["project"], question=p["question"], plan=p["plan"]
    )


ACTION = ActionDef(
    name="literature_search_plan",
    effect_class="egress-query",
    never_auto=(
        "runs up to N external queries (queries x sources x snowball rounds) and writes a dossier "
        "later turns read"
    ),
    requested_by=ANY_TURN,
    contract=CONTRACT,
    preflight=preflight,
    dispatch=dispatch,
    params=Params(required=("project", "question", "plan"), notes=("example",)),
    memory=Memory(scope=project_scope("literature_search_plan"), event=("research", "collected")),
)
