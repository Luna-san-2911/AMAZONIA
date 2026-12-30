"""control_learning_update: Activate or roll back a stored learning update candidate."""

from __future__ import annotations

from ...action_defs.definition import ActionDef, Params, ANY_TURN
from ...effects import require
from ...tool_errors import ArgumentError
from ...storage import PreconditionFailed, ident


CONTRACT = {"update": "candidate ID", "operation": "activate or rollback"}


def summary(p, record):
    rows = []
    rows += [f"Update: {p['update']}", f"Operation: {p['operation']}",
             "Local advisory asset overlay only; no Git push or permission changes."]
    return rows


def preflight(home, store, p):
    from ...skill_overlays import _record

    if set(p) != {"update", "operation"} or p["operation"] not in {"activate", "rollback"}:
        raise PreconditionFailed("Select activate or rollback for one update")
    require(_record, store, p["update"])


def dispatch(home, store, action, p):
    from ...learning_assets import control_update

    return control_update(store, p)


def prepare(home, store, parameters, session):
    if parameters["operation"] not in {"activate", "rollback"} or not store.get(
        "learning_updates", ident(parameters["update"])
    ):
        raise ArgumentError("operation", "Select a recorded learning update and explicit control operation")
    return parameters


ACTION = ActionDef(
    name="control_learning_update",
    effect_class="self-change",
    never_auto=None,
    requested_by=ANY_TURN,
    contract=CONTRACT,
    preflight=preflight,
    dispatch=dispatch,
    summary=summary,
    params=Params(required=("update", "operation")),
    prepare=prepare,
)
