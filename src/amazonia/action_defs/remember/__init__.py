"""remember: Store user-approved project knowledge."""

from __future__ import annotations

from ...action_defs.definition import ActionDef, Params


CONTRACT = {"project": "id", "text": "user-approved knowledge"}


def dispatch(home, store, action, p):
    return home.remember(p["project"], p["text"])


ACTION = ActionDef(
    name="remember",
    effect_class="local-write",
    never_auto=("its notes feed later prompts, so an unreviewed note could steer future turns"),
    contract=CONTRACT,
    preflight=None,
    dispatch=dispatch,
    params=Params(required=("project", "text")),
)
