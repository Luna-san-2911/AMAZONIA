"""F2.2 security review: execution-time conditions for auto-running under a class grant.

Each check fails closed: any doubt, missing value or error means "ask the owner".
- code_task, investigate_code: every model route the run could use is free and local
  (the covered_routes.free_route rule: loopback Ollama, no cloud tag) or the NaviGator BYOK route,
  the owner's authorized free route. Any other provider might be paid, so it asks.
- test_worktree: on Home it runs only in the managed Docker `--network=none` sandbox; a custom
  AMAZONIA_TEST_SANDBOX wrapper (or its pin alone) asks, because its isolation is unknown.
- browser_check: needs no condition. It runs an offline Chromium context
  (`offline=True`, every request routed to the approved files, host resolution mapped to
  NOTFOUND), so it cannot reach the network.
"""
from __future__ import annotations

import os
from urllib.parse import urlsplit


def _navigator(selection) -> bool:
    from .egin_runtime import endpoint_url
    from .providers import NAVIGATOR_URL, parse_model
    provider, _ = parse_model(selection)
    return provider == "byok" and urlsplit(endpoint_url(selection)).hostname == urlsplit(NAVIGATOR_URL).hostname


def _local(selection) -> bool:
    """covered_routes.free_route, restated: that module is outside the capability import
    closure and its bare raises must not enter it (tests/r39/test_r39_bare_raises.py)."""
    import re
    from .egin_runtime import LOCAL_URL
    return (selection.startswith("ollama-local:") and re.search(r"[:-]cloud$", selection, re.I) is None
            and urlsplit(LOCAL_URL).hostname in {"127.0.0.1", "localhost", "::1"})


def _free(selection) -> bool:
    try:
        return isinstance(selection, str) and (_local(selection) or _navigator(selection))
    except Exception:  # noqa: BLE001 - an unparsable route might be paid: ask
        return False


def free_model_route(home, store, parameters) -> bool:
    """True only when every route the worker could use is free (see module doc)."""
    chosen = parameters.get("model") if isinstance(parameters, dict) else None
    if chosen:
        candidates = {chosen}
    else:
        from .onboarding import configured_model
        try:
            candidates = {getattr(home, "active_model", None), configured_model(store.root)} - {None, ""}
        except Exception:  # noqa: BLE001 - unreadable configuration: ask
            return False
    return bool(candidates) and all(_free(c) for c in candidates)


def offline_test_sandbox(home, store, parameters) -> bool:
    """True when test_worktree would use the managed --network=none Docker sandbox on Home."""
    if os.environ.get("AMAZONIA_TEST_SANDBOX") or os.environ.get("AMAZONIA_TEST_SANDBOX_SHA256"):
        return False
    from .managed_code import is_remote
    try:
        return not is_remote(store)
    except Exception:  # noqa: BLE001
        return False


CONDITIONS = {
    "code_task": free_model_route,
    "investigate_code": free_model_route,
    "test_worktree": offline_test_sandbox,
}


def holds(home, store, action, parameters) -> bool:
    check = CONDITIONS.get(action)
    return True if check is None else bool(check(home, store, parameters))
