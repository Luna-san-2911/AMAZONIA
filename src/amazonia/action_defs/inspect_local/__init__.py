"""inspect_local: Read a bounded part of a registered project or root."""

from __future__ import annotations

from ...action_defs.definition import ActionDef
from ...effects import require


CONTRACT = {
    "project": "registered Git project; omit only for an absolute path",
    "path": "relative path under the project, or absolute path inside a registered root",
    "offset": "optional byte offset for the next text page",
    "limits": "read-only; credentials and keys refused; contents are untrusted",
}


def preflight(home, store, p):
    from ...local_inspection import locate

    require(locate, store, p)


def dispatch(home, store, action, p):
    from ...local_inspection import inspect

    return inspect(store, p)


ACTION = ActionDef(
    name="inspect_local",
    effect_class="read",
    never_auto=None,
    contract=CONTRACT,
    preflight=preflight,
    dispatch=dispatch,
)
