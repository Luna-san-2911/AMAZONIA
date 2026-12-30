"""preview_worktree: Preview the diff of a worktree."""

from __future__ import annotations

from ...action_defs.definition import ActionDef, Params, Always, ANY_TURN, Memory
from ...action_defs.shared_memory import worktree_scope
from ...action_defs.shared_preflight import review_worktree


CONTRACT = {"key": "worktree id"}


def dispatch(home, store, action, p):
    from ...code import preview_worktree

    return preview_worktree(store, p["key"])


ACTION = ActionDef(
    name="preview_worktree",
    effect_class="read",
    never_auto=None,
    grant_condition=Always("reads the diff of a recorded worktree"),
    requested_by=ANY_TURN,
    contract=CONTRACT,
    preflight=review_worktree,
    dispatch=dispatch,
    params=Params(required=("key",)),
    memory=Memory(scope=worktree_scope),
)
