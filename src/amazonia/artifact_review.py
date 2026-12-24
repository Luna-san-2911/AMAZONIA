"""Review independently checked text artifacts from a linked coding task."""
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace

from .actions import Actions
from .code import check_worktree_evidence
from .coding_checks import require_current
from .git_worktrees import git, work_lock
from .project_plan import linked_receipt, plan_view
from .storage import Blocked, digest, ident
from .workspace_paths import workspace_path

MAX_PREVIEW = 32_768
FINDINGS = {"reviewed", "needs_followup"}


def _key(project, task):
    return digest([project, task])[:40]


def artifact_sources(row):
    """Return only successful checks explicitly listed in the approved proposal."""
    if not row or row["action"] != "code_task" or row["status"] != "completed":
        return []
    result = row.get("result") or {}
    verification = row.get("verification") or {}
    if (verification.get("status") != "verified" or verification.get("approval") != row["fingerprint"]
            or verification.get("result_sha256") != digest(result)):
        return []
    approved = {(item["path"], item["format"]) for item in (row["parameters"].get("output_checks") or ())}
    checks = result.get("preflight") or {}
    if not checks.get("passed"):
        return []
    return [item for item in (checks.get("artifacts") or ())
            if item.get("passed") is True and item.get("format") in {"json", "text"}
            and (item.get("path"), item.get("format")) in approved][:16]


def _binding(project, task, revision, row, artifact):
    return digest([project, task, revision, row["id"], row["fingerprint"],
                   row["verification"]["result_sha256"], artifact])


def review_summary(store, view, task, row):
    record = store.get("artifact_reviews", _key(view["project"], task["id"]), {})
    if not record:
        return None
    current = is_current_review(view, task, row, record)
    return {"status": "current" if current else "stale", "finding": record["finding"],
            "proposal": record["proposal"], "sha256": record["sha256"],
            "revision": record["revision"], "note": record["note"]}


def is_current_review(view, task, row, record):
    if task["evidence"] != "verified":
        return False
    return any(record["binding"] == _binding(view["project"], task["id"], view["revision"], row, artifact)
               for artifact in artifact_sources(row))


def artifact_review(store, project, task_id, revision, index, *, finding=None):
    project, task_id = ident(project), ident(task_id)
    actions = Actions(SimpleNamespace(store=store))
    with store.transaction("plan-" + digest(project)[:24]):
        view = plan_view(actions, project)
        task = next((item for item in view["tasks"] if item["id"] == task_id), None)
        if view["revision"] != revision or not task or task["evidence"] != "verified":
            raise Blocked("Current verified task evidence is required")
        row = linked_receipt(actions, project, task)
        artifacts = artifact_sources(row)
        if not 0 <= index < len(artifacts):
            raise Blocked("No permitted artifact")
        artifact = artifacts[index]
        key = ident(row["result"]["worktree"]["id"])
        work = store.get("worktrees", key, {})
        if work.get("project") != project:
            raise Blocked("Worktree project scope mismatch")
        root = Path(work["path"]).resolve(strict=True)
        binding = _binding(project, task_id, revision, row, artifact)
        with work_lock(store, "worktree-" + digest(key)[:24]):
            require_current(root, row["result"]["preflight"], git)
            if check_worktree_evidence(store, key, root) != "checks_passed":
                raise Blocked("Independent check evidence is unavailable")
            path = workspace_path(root, artifact["path"])
            if not path.is_file():
                raise Blocked("Expected an ordinary artifact file")
            with path.open("rb") as source:
                raw = source.read(MAX_PREVIEW + 1)
            if len(raw) > MAX_PREVIEW or sha256(raw).hexdigest() != artifact["sha256"]:
                raise Blocked("Artifact changed or exceeds preview limit")
            text = raw.decode("utf-8")
            if finding is not None:
                _save(store, project, task_id, revision, row, artifact, binding, finding)
            return {"path": artifact["path"], "text": text,
                    "sha256": artifact["sha256"], "binding": binding,
                    "review": review_summary(store, view, task, row)}


def _save(store, project, task, revision, row, artifact, binding, body):
    if (not isinstance(body, dict) or set(body) != {"binding", "finding", "note"}
            or body["binding"] != binding or body["finding"] not in FINDINGS):
        raise Blocked("Review the current evidence before recording a finding")
    note = body["note"]
    if not isinstance(note, str) or len(note) > 600 or (note and not note.isprintable()):
        raise ValueError("Use a single-line note of up to 600 characters")
    store.put("artifact_reviews", _key(project, task), {
        "binding": binding, "finding": body["finding"], "note": note, "revision": revision,
        "proposal": row["id"], "sha256": artifact["sha256"],
    })
