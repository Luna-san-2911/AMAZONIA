"""browser_check: Check a static page in an offline browser context."""

from __future__ import annotations

from ...action_defs.definition import ActionDef, Params, Always, ANY_TURN, Memory
from ...action_defs.shared_memory import project_scope
from ...effects import require


CONTRACT = {
    "project": "registered project",
    "worktree": "optional same-project worktree ID",
    "files": ["entry HTML first, then required static assets"],
    "click": "button ID",
    "observe": "result element ID",
    "expected": "exact new visible text after click, desktop and mobile",
}


def summary(p, record):
    import json
    rows = []
    rows += ["Run project JavaScript in disposable sandboxed Chromium contexts at desktop and mobile sizes.",
             "Save local screenshots. Approved files and interaction " + json.dumps(p, sort_keys=True)]
    return rows


def preflight(home, store, p):
    from ...browser_check import approved_files, browser_runtime

    require(browser_runtime)
    require(approved_files, store, p)


def dispatch(home, store, action, p):
    from ...browser_check import run_browser

    return run_browser(store, p)


def prepare(home, store, parameters, session):
    from ...browser_check import prepare_browser

    return prepare_browser(store, parameters)


def assess(params, result):
    from ...outcomes import record

    views = result.get("viewports", [])
    return record("web", [("approved files", params["hashes"], result.get("hashes")),
                          ("desktop and mobile", [1280, 390], [r["width"] for r in views
                           if r.get("passed") is True and r.get("sha256")]),
                          ("interaction", True, result.get("passed"))],
                  failure=None if result.get("passed") else "browser")


def recheck(store, record, result):
    from ...browser_check import receipt_verification

    if not result.get("passed"):
        return {}
    verification = receipt_verification(store, record, result)
    return {"verification": verification} if verification else {}


ACTION = ActionDef(
    name="browser_check",
    effect_class="read",
    never_auto=None,
    grant_condition=Always("the browser context is offline and serves only the approved files"),
    requested_by=ANY_TURN,
    contract=CONTRACT,
    preflight=preflight,
    dispatch=dispatch,
    summary=summary,
    params=Params(
        required=("project", "files", "click", "observe", "expected"),
        optional=("worktree",),
        internal=("hashes",),
    ),
    assess=assess,
    recheck=recheck,
    prepare=prepare,
    memory=Memory(scope=project_scope("browser_check")),
)
