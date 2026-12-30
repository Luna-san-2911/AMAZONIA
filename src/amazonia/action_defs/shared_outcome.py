"""Outcome checks that serve several actions; each action folder imports the ones it uses."""

from __future__ import annotations


def scheduled(domain):
    """Evidence for an action that only hands work to a scheduler: a receipt, and no final outcome yet."""

    def assess(params, result):
        from ..outcomes import record

        return record(domain, [("scheduler receipt", True, bool(result.get("job_id"))),
                               ("final outcome", True, None)],
                      next_step="Inspect scheduler accounting and verify the registered outputs and required QC.")

    return assess


def repository(params, result):
    """Evidence that a project is registered under the approved ID at a Git revision."""
    from ..outcomes import record

    return record("repository", [("project", params["project"], result.get("id")),
                                 ("Git revision", True, bool(result.get("head")))])


def stale_code(result):
    """The receipt answer when a worktree's evidence is no longer current."""
    from ..outcomes import record

    return {"result": {**result, "verification_status": "stale_or_unresolved"},
            "verification": record("code", [("current evidence", True, False)],
                                   next_step="Recheck the current worktree and review patch.")}
