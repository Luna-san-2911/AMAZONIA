"""publish_worktree: Publish a reviewed worktree."""

from __future__ import annotations

from ...action_defs.definition import ActionDef, Params
from ...action_defs.shared_preflight import review_worktree


CONTRACT = {"key": "worktree id", "title": "text", "body": "text", "expected_diff": "reviewed digest"}


def dispatch(home, store, action, p):
    from ...code import publish_worktree

    return publish_worktree(store, **p)


ACTION = ActionDef(
    name="publish_worktree",
    effect_class="publish-credentials",
    never_auto=None,
    contract=CONTRACT,
    preflight=review_worktree,
    dispatch=dispatch,
    params=Params(required=("key", "title", "body", "expected_diff")),
)
