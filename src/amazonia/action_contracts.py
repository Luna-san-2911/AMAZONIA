"""Help text for the existing terminal-approved action contracts.

The contract of each action is defined in its folder under `action_defs`. This is an
on-demand schema reader, NOT a second dispatcher or an agent tool. Actual authorization
and validation remain in Actions.
"""
from __future__ import annotations

import difflib
import json


def describe_action(action: str = "") -> dict:
    """Get the input schema for real-world action proposals."""
    from .action_names import ACTION_NAMES
    if action:
        if action not in ACTION_NAMES:
            raise unknown_action(action)
        from .action_registry import registry
        return {"action": action, "parameters": registry().contract(action)}
    return {"available_actions": sorted(ACTION_NAMES)}


def unknown_action(action):
    """The curated error for an action name that is not approved; never echoes the name."""
    from .action_names import ACTION_NAMES
    from .tool_errors import ArgumentError
    ssh = isinstance(action, str) and any(word in action.casefold() for word in ("ssh", "connect"))
    return ArgumentError("action", "Unknown action; choose one of the allowed actions." + (
        " SSH sessions are opened by the operator with /ssh-connect; register_host registers a new Remote."
        if ssh else ""), allowed=ACTION_NAMES, value=action)


MAX_EXPECTED = 600
_MORE = " ... (truncated; action_schema gives the full contract)"


def expected(action):
    """The short contract of one approved action for an error, capped; None for unknown names."""
    from .action_names import ACTION_NAMES
    if action not in ACTION_NAMES:
        return None
    text = json.dumps(describe_action(action)["parameters"], separators=(",", ":"))
    if len(text) > MAX_EXPECTED:
        text = text[:MAX_EXPECTED - len(_MORE)] + _MORE
    return {"action": action, "parameters": text}


def similar_actions(action):
    """Up to three approved names close to `action`; never the raw value itself."""
    from .action_names import ACTION_NAMES
    if not isinstance(action, str) or not action or len(action) > 200:
        return []
    folded = {name.casefold(): name for name in ACTION_NAMES}
    return [folded[m] for m in difflib.get_close_matches(action.casefold(), list(folded), n=3, cutoff=0.6)]


def with_contract(exc, action):
    """Add the action's expected parameters (or similar names) to an argument error from propose."""
    from .tool_errors import ArgumentError, ToolError
    if isinstance(exc, ToolError):
        if exc.details.get("code") != "INVALID_ARGUMENTS":
            return exc
    elif isinstance(exc, (ValueError, KeyError, TypeError)):
        exc = ArgumentError("parameters", "These parameters do not match the action's contract; "
                            "compare them with expected.", suggested_tools=("action_schema",))
    else:
        return exc
    names = [] if exc.details.get("field") != "action" else similar_actions(action)
    if exc.details.get("field") == "action":
        exc.details["similar_actions"] = names
    contract = expected(names[0] if names else action)
    if contract:
        exc.details["expected"] = contract
    return exc
