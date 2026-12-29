"""Opt-in Entire session provenance for scoped Git coding workers.

The native Egin checkpoint remains authoritative. Entire receives a separate
copy only when the operator has enabled project capture and Entire's Git hooks
and local-only push policy have been verified. Capture failures never re-run
a completed scientific effect.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from .storage import Blocked, Store, atomic_bytes, canonical, digest, write_json


def emit_turn(store: Store, project: str, work: dict, session: str,
              *, runner=None):
    from .entire_agent import session_file, _enabled, _policy
    from .managed_clients import client_command
    project_row = store.get("entire_capture_permissions", project, {})
    if not project_row.get("enabled"):
        return {"status": "off"}
    repo = Path(work["path"]).resolve(strict=True)
    if not _enabled(repo) or not _policy(repo).is_file() or _policy(repo).read_text(encoding="utf-8").strip() != "manual":
        raise Blocked("Entire requires enabled local hooks and manual checkpoint push policy")
    entire = client_command(store.root, "entire")
    if not entire:
        raise Blocked("Entire CLI must be explicitly installed on this host")
    state = store.get("egin_sessions", session)
    if (not state or state.get("inflight") or state.get("status") != "done"
            or not isinstance(state.get("messages"), list)):
        raise Blocked("Cannot capture an unfinished Egin checkpoint")
    destination = session_file(repo, session)
    payload = canonical(state)
    if len(payload) > 16_000_000 or destination.is_symlink():
        raise Blocked("Unsafe or oversized Entire transcript")
    atomic_bytes(destination, payload)
    def files(args):
        proc = subprocess.run(["git", "-C", str(repo), *args],
                              capture_output=True, text=True, check=True, timeout=20)
        return [line for line in proc.stdout.splitlines() if line]
    modified = files(["diff", "--name-only", "HEAD"])
    new_files = files(["ls-files", "--others", "--exclude-standard"])
    removed = files(["diff", "--name-only", "--diff-filter=D", "HEAD"])
    atomic_bytes(destination.with_suffix(".meta.json"),
                 canonical({"modified_files": modified, "new_files": new_files,
                            "deleted_files": removed}))
    runner = runner or subprocess.run
    event = {"session_id": session, "session_ref": str(destination),
             "timestamp": datetime.now(timezone.utc).isoformat()}
    env = {key: value for key, value in os.environ.items()
           if not any(word in key.upper() for word in (
               "TOKEN", "API_KEY", "SECRET", "PASSWORD", "CREDENTIAL"))}
    # A Remote compute job need not activate its Python virtualenv, but Entire
    # discovers external plugins from PATH. Include the trusted Python bin.
    env["PATH"] = str(Path(sys.executable).resolve().parent) + os.pathsep + env.get("PATH", "")
    # Agent hooks are intentionally local. Git checkpoints are not pushed by
    # AMAZONIA; only the researcher can explicitly publish them with Entire.
    previous = store.get("entire_capture_receipts", session)
    hooks = ("turn-start", "stop") if previous else ("session-start", "turn-start", "stop")
    for name in hooks:
        result = runner([*entire, "hooks", "amazonia", name],
                        input=canonical(event), cwd=repo, env=env,
                        capture_output=True, timeout=30)
        if result.returncode:
            raise Blocked("Entire local hook failed: " + name)
    receipt = {"project": project, "session": session,
               "native_checkpoint_sha256": digest(state),
               "capture": "local_only", "output": str(destination)}
    store.put("entire_capture_receipts", session, receipt)
    return {"status": "captured_locally", "checkpoint_sha256": receipt["native_checkpoint_sha256"]}


def capture_turn(store, project, work, evidence, response, session=None):
    """Save one worker turn's trace, then offer the run to Entire; returns the cursor fields.

    `session` is the run's own Egin checkpoint (worker_continuation.session_key: the worktree ID
    for run 0, `<ID>-r<N>` for a continued run); without it the worktree ID, run 0's, is used.
    """
    session = session or work["id"]
    trace = evidence / ("turn-" + uuid4().hex + ".json")
    write_json(trace, {"events": response["turn_events"], "stats": response["stats"]})
    capture = "disabled"
    try:
        receipt = emit_turn(store, project, work, session)
        capture = ("disabled" if receipt["status"] == "off" else receipt["status"])
    except (Blocked, OSError):
        # Entire is optional evidence, never reason to replay work.
        capture = "needs_reconciliation"
        store.put("entire_capture_warnings", work["id"],
                  {"status": capture})
    return {"summary": response["text"][-12000:], "trace": str(trace), "capture": capture}


def search_history(store: Store, project: str, query: str, *, runner=None):
    """Optional read-only retrieval; no automatic cross-project indexing."""
    from .managed_clients import client_command
    if not store.get("entire_review_permissions", project, {}).get("enabled"):
        raise Blocked("Entire history search requires explicit project authorization")
    rec = store.get("projects", project)
    if not rec:
        raise Blocked("Unknown Git project")
    if not isinstance(query, str) or not 3 <= len(query) <= 220:
        raise ValueError("Bounded local history query required")
    command = client_command(store.root, "entire")
    if not command:
        raise Blocked("Entire CLI is not installed")
    runner = runner or subprocess.run
    result = runner([*command, "search", query, "--json", "--compact"],
                    cwd=Path(rec["path"]), capture_output=True, timeout=40)
    if result.returncode:
        raise Blocked("Entire search unavailable; existing project evidence remains authoritative")
    if len(result.stdout) > 120_000:
        raise Blocked("Entire result exceeds context budget")
    return {"source": "entire", "trusted": False, "result": result.stdout.decode("utf-8", "replace")}
