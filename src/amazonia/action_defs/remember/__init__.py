"""remember: Store user-approved project knowledge."""

from __future__ import annotations

from ...action_defs.definition import ActionDef, Params, Untracked
from ...effects import refusal
from ...request_words import asks_to_keep


CONTRACT = {"project": "id", "text": "user-approved knowledge"}


def dispatch(home, store, action, p):
    from ... import notes
    from ...tool_errors import ToolError

    request = notes.normalize({"project": p["project"], "text": p["text"]})
    try:
        result = notes.apply(home.vault, request)
    except ToolError as exc:
        if set(p) != {"project", "text"} or exc.details.get("availability") != "unavailable":
            raise
        return home.remember(p["project"], p["text"])
    return {"stored": True, "line": result["line"]}


def preflight(home, store, p):
    from ... import notes
    from ...tool_errors import ToolError

    request = notes.normalize({"project": p["project"], "text": p["text"]})
    try:
        notes.check(home.vault, request)
    except ToolError as exc:
        if set(p) != {"project", "text"} or exc.details.get("availability") != "unavailable":
            raise refusal(exc) from exc


ACTION = ActionDef(
    name="remember",
    effect_class="local-write",
    never_auto=("its notes feed later prompts, so an unreviewed note could steer future turns"),
    requested_by=asks_to_keep,
    contract=CONTRACT,
    preflight=preflight,
    dispatch=dispatch,
    params=Params(required=("project", "text")),
    memory=Untracked("The approved note is its own record."),
)
