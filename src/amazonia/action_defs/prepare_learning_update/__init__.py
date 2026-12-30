"""prepare_learning_update: Record a candidate replacement for a skill or role asset."""

from __future__ import annotations

from ...action_defs.definition import ActionDef
from ...action_defs.shared_preflight import unchanged
from ...storage import PreconditionFailed, digest


CONTRACT = {
    "repository": "registered local AMAZONIA Git project",
    "kind": "skill or role",
    "name": "existing asset",
    "candidate": "complete replacement Markdown",
    "expected_baseline": "current asset SHA256 from skill_library(asset)",
    "instincts": ["one to five active, explicitly generalized instinct IDs"],
}


def preflight(home, store, p):
    from ...learning_assets import prepare_update

    unchanged(
        prepare_update,
        p,
        {"path", "packaged_sha256", "instinct_revisions"},
        "Asset or instinct revision changed after approval",
        store,
    )
    if store.get("learning_updates", "u-" + digest(p)[:40]):
        raise PreconditionFailed("Candidate already recorded; inspect the existing update")


def dispatch(home, store, action, p):
    from ...learning_assets import create_update

    return create_update(store, p)


ACTION = ActionDef(
    name="prepare_learning_update",
    effect_class="self-change",
    never_auto=None,
    contract=CONTRACT,
    preflight=preflight,
    dispatch=dispatch,
)
