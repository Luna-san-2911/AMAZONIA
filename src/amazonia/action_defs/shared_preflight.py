"""Read-only preconditions of approved actions, checked before the first effect.

The dispatcher runs these inside its single checks region (effects.py), before any
handler code. Each check repeats a refusal the effect phase would also reach, mostly
through a predicate shared with that phase, so preflight only moves that refusal ahead
of any effect. A check must not write, lock, create directories, start a process, open a
socket or database, or contact a Remote; a remote precondition stays in the effect phase.
"Failed before any effect" relies on that, and tests/r38/test_r38_preflight_readonly.py
exercises every action's check on one passing and one failing parameter set under an audit
hook. The effect ledger is only a backstop. The effect phase keeps its own checks, so a
race or a check left out here still raises there, after the region, and reconciles.

This module holds the checks that several actions share; an action with its own check
defines it in its folder.
"""

from __future__ import annotations

from pathlib import Path

from ..effects import require
from ..storage import PreconditionFailed, digest, ident

WORKTREE_UNAVAILABLE = "The recorded worktree directory is unavailable; inspect the worktree record"


def host_known(home, store, p):
    require(home.host, p["host"])


def refuse(problem):
    if problem:
        raise PreconditionFailed(problem)


def directory(value, message):
    try:
        path = Path(value).expanduser().resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise PreconditionFailed(message) from exc
    return path


def worktree_record(home, store, p):
    record = store.get("worktrees", require(ident, p["key"]))
    if not record:
        raise PreconditionFailed("Unknown worktree")
    return record


def review_worktree(home, store, p):
    directory(worktree_record(home, store, p)["path"], WORKTREE_UNAVAILABLE)


def evidence_file(home, store, p):
    path = directory(p["path"], "The approved evidence file does not exist")
    if not path.is_file() or path.stat().st_size > 500_000:
        raise PreconditionFailed("Expected a bounded exported JSON evidence file")


def batch_unchanged(home, store, p):
    prior = store.get("investigation_batches", require(ident, p["batch_id"]), {})
    if prior and prior["binding"] != digest(p):
        raise PreconditionFailed("Investigation batch contract changed; choose a new batch ID")


def unchanged(prepare, prepared, dropped, message, store):
    """Refuse when preparing the request again, without the fields set at approval, differs."""
    if require(prepare, store, {k: v for k, v in prepared.items() if k not in dropped}) != prepared:
        raise PreconditionFailed(message)


def active_policy(paused):
    """A check that the evolution policy exists and is active; `paused` is the refusal text."""

    def check(home, store, p):
        from ..evolution import EvolutionPolicy, policy_active

        record = store.get("evolution_policies", require(ident, p["policy_id"]))
        if not record:
            raise PreconditionFailed("Unknown evolution policy")
        if not policy_active(store, require(lambda: EvolutionPolicy(**record["policy"]))):
            raise PreconditionFailed(paused)

    return check


def search_query(kind):
    """A check of one public search query of the given kind."""

    def check(home, store, p):
        from ..scout import check_query

        require(check_query, kind, p["query"], p.get("limit", 8))

    return check
