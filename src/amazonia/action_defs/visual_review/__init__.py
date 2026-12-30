"""visual_review: Review an image or PDF page with a vision-capable model."""

from __future__ import annotations

from ...action_defs.definition import ActionDef, Params, ANY_TURN, Memory
from ...action_defs.shared_memory import project_scope
from ...grant_conditions import loopback_model_route
from ...action_defs.shared_prepare import selected_model


CONTRACT = {
    "project": "registered Git project",
    "path": "relative image or PDF path",
    "page": "optional PDF page, 1-250",
    "question": "bounded question",
    "model": "optional vision-capable model; its endpoint receives a reduced-resolution PNG",
}


def summary(p, record):
    rows = []
    rows += [f"Artifact: {p['project']} / {p['path']} (page {p['page']})",
             f"Destination: {p['endpoint']} · {p['model']}",
             f"Purpose: {p['question']}", f"Source SHA-256: {p['sha256']}",
             "One reduced-resolution PNG will be sent to this model endpoint."]
    return rows


def dispatch(home, store, action, p):
    from ...visual_review import visual_review

    return visual_review(store, p)


def prepare(home, store, parameters, session):
    from ...visual_review import prepare_review

    return prepare_review(store, parameters, selected_model(home, store, parameters))


ACTION = ActionDef(
    name="visual_review",
    effect_class="read",
    never_auto=None,
    grant_condition=loopback_model_route,
    requested_by=ANY_TURN,
    contract=CONTRACT,
    preflight=None,
    dispatch=dispatch,
    summary=summary,
    params=Params(
        required=("project", "path", "question"), optional=("page", "model"), internal=("endpoint", "sha256")
    ),
    prepare=prepare,
    memory=Memory(scope=project_scope("visual_review")),
)
