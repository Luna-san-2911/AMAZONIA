"""preview_worktree: Preview the diff of a worktree."""

from __future__ import annotations

from ...action_defs.definition import ActionDef, Params
from ...action_defs.shared_preflight import review_worktree


CONTRACT = {"key": "worktree id"}


def dispatch(home, store, action, p):
    from ...code import preview_worktree

    return preview_worktree(store, p["key"])


ACTION = ActionDef(
    name="preview_worktree",
    effect_class="read",
    never_auto=None,
    contract=CONTRACT,
    preflight=review_worktree,
    dispatch=dispatch,
    params=Params(required=("key",)),
)
