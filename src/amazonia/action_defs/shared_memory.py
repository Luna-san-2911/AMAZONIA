"""Project memory rules that several action folders share.

Each folder names its rule in `ActionDef.memory`. The scope functions take `(store, p)`, the
proof functions take `(p, result)` and the failure check takes `(store, p, exc)`. project_memory
is imported inside the functions: it looks actions up in the registry, which loads these folders.
"""

from __future__ import annotations

from ..storage import Blocked, ident


def project_scope(prefix: str):
    """Scope `<prefix>:<project>` for an action whose parameters name one project."""

    def scope(store, p):
        project = ident(p["project"])
        return project, prefix + ":" + project

    return scope


def batch_scope(store, p):
    return ident(p["project"]), "investigation:" + ident(p["batch_id"])


def task_scope(store, p):
    return ident(p["project"]), "code:" + ident(p["task_id"])


def contract_scope(store, p):
    contract = p["contract"]
    return ident(contract["project"]), "campaign:" + ident(contract["id"])


def delegation_scope(store, p):
    """A campaign that a Remote delegation records; unknown delegations have no scope."""
    delegation = store.get("delegations", ident(p["id"]))
    if delegation:
        return ident(delegation["contract"]["project"]), "campaign:" + ident(p["id"])
    return None


def worktree_scope(store, p):
    work = store.get("worktrees", ident(p["key"]))
    if work:
        return ident(work["project"]), "worktree:" + ident(p["key"])
    return None


def worktree_test_proof(p, result):
    """A test run is verified only by its own passing evidence."""
    if not isinstance(result, dict):
        return "completed", ""
    if not result.get("evidence"):
        return "unconfirmed", ""
    if result.get("passed") is True:
        return "verified", "test:" + ident(p["key"])
    return "failed", ""


def code_task_proof(p, result):
    """A code task is verified only by its own passing preflight."""
    preflight = result.get("preflight") if isinstance(result, dict) else None
    if isinstance(preflight, dict) and preflight.get("passed") is True and preflight.get("evidence"):
        return "verified", "preflight:" + ident(p["task_id"])
    return "completed", ""


def accepted_campaign_proof(p, result):
    """An accepted campaign is verified only when its reviewed QC receipt is present."""
    if isinstance(result, dict) and bool(result.get("qc_receipt_sha256")):
        return "accepted", "qc:" + ident(p["id"])
    return "observed", ""


def code_task_failure_confirmed(store, p, exc) -> bool:
    """A textual exception alone is not evidence; an independently run preflight must have failed."""
    from .. import project_memory

    return (isinstance(exc, Blocked) and str(exc).startswith("Sandbox preflight failed")
            and project_memory._independent_preflight_failure(store, ident(p["project"]), p["task_id"]))
