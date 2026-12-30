"""test_worktree: Run an approved test command in a worktree sandbox."""

from __future__ import annotations

from ...action_defs.definition import ActionDef, Params, ANY_TURN, Memory
from ...action_defs.shared_memory import worktree_scope, worktree_test_proof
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


def assess(params, result):
    from ...outcomes import record

    return record("code", [("exit code", 0, result.get("exit_code")),
                           ("stable candidate", True, result.get("worktree_unchanged_during_tests"))],
                  failure="application" if result.get("passed") is False else None)


def recheck(store, record, result):
    from pathlib import Path

    from ...action_defs.shared_outcome import stale_code
    from ...coding_checks import require_current
    from ...git_worktrees import git
    from ...storage import Blocked

    if not result.get("passed"):
        return {}
    try:
        work = store.get("worktrees", record["parameters"]["key"])
        if not work:  # the recorded evidence can no longer be compared
            return stale_code(result)
        require_current(Path(work["path"]), result, git)
    except (Blocked, OSError):
        return stale_code(result)
    return {}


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
    assess=assess,
    recheck=recheck,
    memory=Memory(scope=worktree_scope, event=("test", "completed"), proof=worktree_test_proof),
)
