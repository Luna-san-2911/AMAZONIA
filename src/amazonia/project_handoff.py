"""Read-only project handoffs and scoped candidate review."""
from pathlib import Path
from types import SimpleNamespace

from .actions import Actions
from .code import _check_review_paths
from .git_worktrees import git, work_lock
from .project_plan import linked_receipt, plan_view
from .storage import Blocked, digest, ident


def handoff(actions, project, *, include_notes=False):
    from .artifact_review import review_summary

    view = plan_view(actions, project)
    lines = [f"Project {view['project']}", f"Plan revision {view['revision']}"]
    for task in view["tasks"]:
        lines.append(f"\nTask {task['id']} ({task['status']})")
        if task["blocked_by"]:
            lines.append("Blocked by " + ", ".join(task["blocked_by"]))
        lines.append(f"Evidence {task['evidence']}")
        if task["proposal"]:
            lines.append(f"Proposal {task['proposal']}")
        row = linked_receipt(actions, project, task)
        if row:
            source = row.get("verification", {}).get("result_sha256")
            if isinstance(source, str) and len(source) == 64 and all(
                    c in "0123456789abcdef" for c in source):
                lines.append(f"Recorded result SHA-256 {source}")
        review = review_summary(actions.store, view, task, row)
        if review:
            lines.append(f"Artifact review {review['status']} ({review['finding']})")
            lines.append(f"Reviewed plan revision {review['revision']}")
            lines.append(f"Reviewed proposal {review['proposal']}")
            lines.append(f"Reviewed artifact SHA-256 {review['sha256']}")
            if include_notes and review["note"]:
                lines.append(f"Review note {review['note']}")
        notes = task.get("engineering", {})
        for key, label in (("decisions", "Decisions"), ("questions", "Open questions")):
            entries = notes.get(key, [])
            lines.append(f"{label} ({len(entries)})")
            if include_notes:
                lines.extend("- " + entry for entry in entries)
    lines.append("\nNext approved step")
    if any(task["status"] in {"executing", "needs_reconciliation", "unverified", "unresolved"}
           for task in view["tasks"]):
        lines.append("Inspect unresolved or stale evidence before any retry.")
    elif any(task["status"] == "failed" for task in view["tasks"]):
        lines.append("A failed task ran nothing. Correct its precondition, then propose a new "
                     "action. This export authorizes no action.")
    else:
        lines.append("Review the plan and approval queue. This export authorizes no action.")
    return "\n".join(lines) + "\n"


def task_diff(store, project, task_id, revision):
    actions = Actions(SimpleNamespace(store=store))
    task_id = ident(task_id)
    view = plan_view(actions, project)
    if view["revision"] != revision:
        raise Blocked("Plan changed. Refresh before opening evidence.")
    task = next((task for task in view["tasks"] if task["id"] == task_id), None)
    row = linked_receipt(actions, project, task) if task else None
    if not row or row["action"] != "code_task" or row["status"] != "completed":
        raise Blocked("No completed coding candidate for this task.")
    plan = store.get("project_plans", project)
    saved = next(item for item in plan["tasks"] if item["id"] == task_id)
    if plan["revision"] != revision or saved.get("fingerprint") != row["fingerprint"]:
        raise Blocked("Candidate approval binding changed.")
    key = ident(row["result"]["worktree"]["id"])
    work = store.get("worktrees", key, {})
    if work.get("project") != project:
        raise Blocked("Worktree project scope mismatch.")
    root = Path(work["path"]).resolve(strict=True)
    with store.transaction("git-" + digest(project)[:24]), work_lock(
            store, "worktree-" + digest(key)[:24]):
        _check_review_paths(root)
        diff = git(root, "diff", "--no-ext-diff", "--no-textconv", "HEAD", "--")
        if len(diff) > 100_000:
            raise Blocked("Diff exceeds the Hub preview limit.")
        current = plan_view(actions, project)
        if current["revision"] != revision:
            raise Blocked("Plan changed. Refresh before opening evidence.")
        status = next(item["evidence"] for item in current["tasks"] if item["id"] == task_id)
    return {"diff": diff, "evidence": status, "proposal": row["id"],
            "note": "Tracked and staged files only. Use terminal review to include untracked files."}
