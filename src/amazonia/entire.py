"""Read-only Entire development oversight and opt-in Pi capture configuration.

Entire is not an optimizer and does not replace GitHub PRs. A mirrored GitHub
PR may be reviewed as an Entire Trail. The CLI is optional and is never used
to publish raw prompts automatically by this module.
"""
from __future__ import annotations
import os
import re
import shutil  # retained for integrations that patch the system CLI lookup
from pathlib import Path

from .process import run
from .managed_clients import client_command
from .storage import Blocked, Store, checksum, contained, ident

def capture_settings(store: Store, worktree: dict, *, enabled: bool = False) -> dict:
    """Validate a *per-task* affirmative choice and a pinned trusted extension.

    Entire extension executes code within Pi. Restrict it to a local file in
    the selected worktree whose SHA256 was approved by the operator, not merely
    a filename, GitHub mirror setting, or a user-controlled environment flag.
    An independently reviewed Pi sandbox is required elsewhere in the stack.
    """
    if not enabled:
        return {"enabled": False, "argv": [], "session_dir": None,
                "status": "disabled_by_default"}
    root = Path(worktree["path"]).resolve(strict=True)
    expected = os.environ.get("AMAZONIA_ENTIRE_EXTENSION_SHA256", "")
    if not re.fullmatch(r"[a-f0-9]{64}", expected):
        raise Blocked("Entire capture requires approved 64-character extension SHA256")
    entire_binary = client_command(store.root, "entire")
    if entire_binary is None:
        raise Blocked("Entire CLI is unavailable; capture not enabled")
    # GitHub mirroring alone does not activate Entire Git/Pi hooks.
    # Inspect the selected checkout, never auto-run 'entire enable' here.
    status = run([*entire_binary, "status"], cwd=root, timeout=20, limit=30_000)
    status_text = status.stdout.lower()
    if (status.code or "disabled" in status_text or
            "not enabled" in status_text or
            not re.search(r"\benabled\b", status_text)):
        raise Blocked("Entire is not confirmed enabled for this worktree; inspect 'entire status' locally")
    extension = root / ".pi/extensions/entire/index.ts"
    if extension.is_symlink():
        raise Blocked("Entire extension symlink is not allowed")
    extension = contained(root, extension)
    if not extension.is_file() or checksum(extension) != expected:
        raise Blocked("Entire extension differs from the reviewed and pinned extension")
    session_dir = store.root / "development_sessions" / ident(worktree["id"])
    session_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    return {"enabled": True, "argv": ["--extension", str(extension),
                                     "--session-dir", str(session_dir)],
            "session_dir": str(session_dir),
            "status": "capture_enabled_not_checkpoint_verified"}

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
