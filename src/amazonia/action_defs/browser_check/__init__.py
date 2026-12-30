"""browser_check: Check a static page in an offline browser context."""

from __future__ import annotations

from ...action_defs.definition import ActionDef
from ...effects import require


CONTRACT = {
    "project": "registered project",
    "worktree": "optional same-project worktree ID",
    "files": ["entry HTML first, then required static assets"],
    "click": "button ID",
    "observe": "result element ID",
    "expected": "exact new visible text after click, desktop and mobile",
}


def preflight(home, store, p):
    from ...browser_check import approved_files, browser_runtime

    require(browser_runtime)
    require(approved_files, store, p)


def dispatch(home, store, action, p):
    from ...browser_check import run_browser

    return run_browser(store, p)


ACTION = ActionDef(
    name="browser_check",
    effect_class="read",
    never_auto=None,
    contract=CONTRACT,
    preflight=preflight,
    dispatch=dispatch,
)
