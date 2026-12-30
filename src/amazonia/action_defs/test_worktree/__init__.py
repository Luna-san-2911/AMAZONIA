"""test_worktree: Run an approved test command in a worktree sandbox."""

from __future__ import annotations

from ...action_defs.definition import ActionDef, Params, ANY_TURN
from ...grant_conditions import offline_test_sandbox
from ...action_defs.shared_preflight import WORKTREE_UNAVAILABLE, directory, worktree_record
from ...effects import require


CONTRACT = {"key": "worktree id", "argv": ["approved command and args"], "timeout": "seconds"}


def preflight(home, store, p):
    record = worktree_record(home, store, p)
    from ...code import check_test_request

    require(check_test_request, p["argv"], p.get("timeout", 300))
    directory(record["path"], WORKTREE_UNAVAILABLE)


def dispatch(home, store, action, p):
    from ...code import test_worktree

    return test_worktree(store, **p)


ACTION = ActionDef(
    name="test_worktree",
    effect_class="local-write",
    never_auto=None,
    grant_condition=offline_test_sandbox,
    requested_by=ANY_TURN,
    contract=CONTRACT,
    preflight=preflight,
    dispatch=dispatch,
    params=Params(required=("key", "argv"), optional=("timeout",)),
)
