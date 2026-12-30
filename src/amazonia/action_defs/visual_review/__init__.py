"""visual_review: Review an image or PDF page with a vision-capable model."""

from __future__ import annotations

from ...action_defs.definition import ActionDef


CONTRACT = {
    "project": "registered Git project",
    "path": "relative image or PDF path",
    "page": "optional PDF page, 1-250",
    "question": "bounded question",
    "model": "optional vision-capable model; its endpoint receives a reduced-resolution PNG",
}


def dispatch(home, store, action, p):
    from ...visual_review import visual_review

    return visual_review(store, p)


ACTION = ActionDef(
    name="visual_review",
    effect_class="read",
    never_auto=None,
    contract=CONTRACT,
    preflight=None,
    dispatch=dispatch,
)
