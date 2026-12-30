"""control_learning_update: Activate or roll back a stored learning update candidate."""

from __future__ import annotations

from ...action_defs.definition import ActionDef
from ...effects import require
from ...storage import PreconditionFailed


CONTRACT = {"update": "candidate ID", "operation": "activate or rollback"}


def preflight(home, store, p):
    from ...skill_overlays import _record

    if set(p) != {"update", "operation"} or p["operation"] not in {"activate", "rollback"}:
        raise PreconditionFailed("Select activate or rollback for one update")
    require(_record, store, p["update"])


def dispatch(home, store, action, p):
    from ...learning_assets import control_update

    return control_update(store, p)


ACTION = ActionDef(
    name="control_learning_update",
    effect_class="self-change",
    never_auto=None,
    contract=CONTRACT,
    preflight=preflight,
    dispatch=dispatch,
)
