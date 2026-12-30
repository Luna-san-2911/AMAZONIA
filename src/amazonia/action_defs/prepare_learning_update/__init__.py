"""prepare_learning_update: Record a candidate replacement for a skill or role asset."""

from __future__ import annotations

from ...action_defs.definition import ActionDef, Params
from ...request_words import asks_to_learn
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


def summary(p, record):
    rows = []
    rows += [f"Repository: {p['repository']}", f"Asset: {p['path']}",
             f"Baseline digest: {p['expected_baseline']}",
             "Creates one local candidate file in an isolated worktree; no activation or upload.",
             "Review the complete replacement Markdown with details before approval."]
    return rows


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


def prepare(home, store, parameters, session):
    from ...learning_assets import prepare_update

    return prepare_update(store, parameters)


ACTION = ActionDef(
    name="prepare_learning_update",
    effect_class="self-change",
    never_auto=None,
    requested_by=asks_to_learn,
    contract=CONTRACT,
    preflight=preflight,
    dispatch=dispatch,
    summary=summary,
    params=Params(
        required=("repository", "kind", "name", "candidate", "expected_baseline", "instincts"),
        internal=("path", "packaged_sha256", "instinct_revisions"),
    ),
    prepare=prepare,
)
