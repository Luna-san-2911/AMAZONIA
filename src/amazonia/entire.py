"""Read-only Entire development oversight for authorized project Trails.

Entire is not an optimizer and does not replace GitHub PRs. A mirrored GitHub
PR may be reviewed as an Entire Trail. The CLI is optional and is never used
to publish raw prompts automatically by this module.
"""
from __future__ import annotations
import shutil  # retained for integrations that patch the system CLI lookup
from pathlib import Path

from .process import run
from .managed_clients import client_command
from .storage import Blocked, Store, ident

def read_trail(store: Store, project: str, *, runner=run) -> dict:
    """Read status for an *existing* Entire Trail; never create or merge it."""
    project = ident(project)
    rec = store.get("projects", project)
    if rec is None:
        raise Blocked("Unknown registered Git project")
    if store.get("entire_review_permissions", project, {}).get("enabled") is not True:
        raise Blocked("Researcher must explicitly authorize Entire review for this project")
    repo = Path(rec["path"]).resolve(strict=True)
    entire = client_command(store.root, "entire")
    if not entire:
        raise Blocked("Entire CLI is not installed or authenticated on Home")
    results = {}
    for name, args in (
        ("status", ["status"]),
        ("trail", ["trail", "show"]),
        ("findings", ["trail", "finding"]),
    ):
        response = runner([*entire, *args], cwd=repo, timeout=30, limit=200_000)
        if response.code:
            results[name] = {"available": False, "reason": "CLI unavailable or unconfigured"}
        else:
            # Entire may return prose or JSON across CLI versions; label as
            # external, untrusted development evidence.
            results[name] = {"available": True, "text": response.stdout[:200_000]}
    return {"project": project, "source": "entire-cli",
            "read_only": True, "results": results,
            "note": "No native checkpoint is guaranteed merely by GitHub synchronization"}
