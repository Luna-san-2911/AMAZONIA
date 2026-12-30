"""publish_worktree: Publish a reviewed worktree."""

from __future__ import annotations

from ...action_defs.definition import ActionDef, Params, ANY_TURN, Memory
from ...action_defs.shared_memory import worktree_scope
from ...action_defs.shared_preflight import review_worktree


CONTRACT = {"key": "worktree id", "title": "text", "body": "text", "expected_diff": "reviewed digest"}


def dispatch(home, store, action, p):
    from ...code import publish_worktree

    return publish_worktree(store, **p)


def assess(params, result):
    from ...outcomes import record

    return record("publication", [("commit", True, bool(result.get("commit"))),
                                  ("draft PR", True, bool(result.get("pull_request")) and result.get("draft"))])


ACTION = ActionDef(
    name="publish_worktree",
    effect_class="publish-credentials",
    never_auto=None,
    requested_by=ANY_TURN,
    contract=CONTRACT,
    preflight=review_worktree,
    dispatch=dispatch,
    params=Params(required=("key", "title", "body", "expected_diff")),
    assess=assess,
    memory=Memory(scope=worktree_scope, event=("code", "completed")),
)
