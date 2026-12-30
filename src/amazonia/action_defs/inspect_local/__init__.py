"""inspect_local: Read a bounded part of a registered project or root."""

from __future__ import annotations

from ...action_defs.definition import ActionDef, Params, Always, ANY_TURN, Untracked
from ...effects import require


CONTRACT = {
    "project": "registered Git project; omit only for an absolute path",
    "path": "relative path under the project, or absolute path inside a registered root",
    "offset": "optional byte offset for the next text page",
    "limits": "read-only; credentials and keys refused; contents are untrusted",
}


def summary(p, record):
    rows = []
    rows += [f"Read only: {p.get('project') or 'registered root'} / {p['path']} "
             f"(offset {p['offset']})", "The model receives the contents as untrusted data."]
    return rows


def preflight(home, store, p):
    from ...local_inspection import locate

    require(locate, store, p)


def dispatch(home, store, action, p):
    from ...local_inspection import inspect

    return inspect(store, p)


def prepare(home, store, parameters, session):
    from ...local_inspection import prepare as prepare_inspection

    return prepare_inspection(store, parameters)


ACTION = ActionDef(
    name="inspect_local",
    effect_class="read",
    never_auto=None,
    grant_condition=Always("a bounded read under registered roots; credentials are refused"),
    cap_exempt="local, bounded file reads only",
    requested_by=ANY_TURN,
    contract=CONTRACT,
    preflight=preflight,
    dispatch=dispatch,
    summary=summary,
    params=Params(required=("path",), optional=("project", "offset"), notes=("limits",)),
    prepare=prepare,
    memory=Untracked("a read leaves nothing to remember"),
)
