"""Registered Git projects, isolated worktrees and reviewed publication."""
from __future__ import annotations

import re
from pathlib import Path
from .git_worktrees import git, prepare_worktree, register_project
from .process import checked
from .git_worktrees import work_lock
from .storage import Blocked, Store, ident, digest


def validate_preflight(tests):
    """Normalize bounded, explicitly approved argv-only sandbox tests."""
    if tests is None:
        return []
    if not isinstance(tests, list) or len(tests) > 12:
        raise ValueError("Provide at most twelve preflight test commands")
    result = []
    for argv in tests:
        if (not isinstance(argv, list) or not 1 <= len(argv) <= 32
                or any(not isinstance(part, str) or not part or "\0" in part
                       or len(part) > 4096 for part in argv)):
            raise ValueError("Each preflight test must be nonempty bounded argv")
        result.append(list(argv))
    return result


def validate_reproduction(reproduction, tests, write, test_seconds, repairs):
    if reproduction is None:
        return None
    if (not isinstance(reproduction, dict) or not {"test", "exit_code"} <= set(reproduction) <= {"test", "exit_code", "failure_contains"}
            or type(reproduction["test"]) is not int or not 1 <= reproduction["test"] <= len(tests)
            or type(reproduction["exit_code"]) is not int or not 1 <= reproduction["exit_code"] <= 124):
        raise ValueError("Reproduction needs an approved test number (starting at 1) and a failure exit code (1-124)")
    if "failure_contains" in reproduction:
        marker = reproduction["failure_contains"]
        if not isinstance(marker, str) or not marker.strip() or len(marker) > 300 or "\0" in marker:
            raise ValueError("Choose a bounded failure signature from the expected diagnostic")
    if not write or test_seconds < 2 * (repairs + 2):
        raise ValueError("Reproduction requires code edits and at least two test seconds per round")
    return reproduction


def validate_exploration(seconds, available, maximum=300):
    """Validate the preapproved budget for model-directed sandbox diagnostics."""
    if type(seconds) is not int or not 0 <= seconds <= maximum:
        raise ValueError(f"Exploratory sandbox budget must be 0–{maximum} seconds")
    if seconds and seconds > available - 20:
        raise ValueError("Leave at least 20 seconds for reasoning after reserving exploratory commands")
    return seconds


def check_worktree_evidence(store, key, root):
    """A manual test can supplement, never replace, the original required suite."""
    from .coding_checks import require_current
    run = store.get("worker_runs", key)
    latest = store.get("worktree_checks", key)
    if run:
        if run.get("status") != "completed":
            raise Blocked("Unresolved coding worker; reconcile before publishing")
        original = run["result"].get("preflight")
        if original:
            require_current(root, original, git)
    if latest or run:
        require_current(root, latest, git)
        return "checks_passed"
    return "checks_not_configured"


def _check_staged_files(root):
    from .workspace_paths import entries
    if git(root, "diff", "--name-only") or git(root, "ls-files", "--others", "--exclude-standard"):
        raise Blocked("Unstaged worktree changes; re-review before publication")
    included = {path.relative_to(root).as_posix() for path in entries(root)}
    staged = git(root, "diff", "--cached", "--name-only", "--diff-filter=ACMRT", "-z")
    if any(name and name not in included for name in staged.split("\0")):
        raise Blocked("Staged file excluded from the verified snapshot")


def _check_review_paths(root):
    from .workspace_paths import workspace_path
    tracked = git(root, "diff", "--no-renames", "--name-only", "-z", "HEAD")
    new = git(root, "ls-files", "--others", "--exclude-standard", "-z")
    staged = git(root, "diff", "--cached", "--no-renames", "--name-only", "-z")
    for name in filter(None, (tracked + "\0" + new + "\0" + staged).split("\0")):
        try:
            workspace_path(root, name, create=True)
        except Blocked:
            raise Blocked("Protected development, credential or research data requires separate review") from None


def publish_worktree(store: Store, key: str, title: str, body: str,
                     expected_diff: str):
    """Explicit operator approval required; push only an AMAZONIA branch.

    The caller must preview the exact staged diff, including new files.
    No force push, merge, repo visibility change or automatic public export.
    """
    rec = store.get("worktrees", ident(key))
    if not rec:
        raise Blocked("Unknown worktree")
    root = Path(rec["path"]).resolve(strict=True)
    with store.transaction("git-" + digest(rec["project"])[:24]), work_lock(store, "worktree-" + digest(key)[:24]):
        if git(root, "symbolic-ref", "--short", "HEAD") != rec["branch"]:
            raise Blocked("Unexpected branch")
        _check_review_paths(root)
        # The preview stages files, after which digest binds the exact contents.
        current = git(root, "diff", "--cached", "--binary")
        if not current or digest(current) != expected_diff:
            raise Blocked("Staged diff changed or empty; re-review")
        from .learning_assets import check_publishable
        check_publishable(store, rec)
        origin = git(root, "remote", "get-url", "origin")
        if not re.fullmatch(r"(https://github\.com/|git@github\.com:)[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+(?:\.git)?", origin):
            raise Blocked("Expected a GitHub origin")
        from .managed_clients import client_command
        gh = client_command(store.root, "gh")
        if not gh:
            raise Blocked("GitHub CLI is missing. Run amazonia setup github before publishing.")
        if check_worktree_evidence(store, key, root) == "checks_passed":
            _check_staged_files(root)
            run = store.get("worker_runs", key, {})
            receipt = run.get("result", {}).get("preflight") or {}
            if receipt.get("patch") and git(root, "write-tree") != receipt["patch"]["tree"]:
                raise Blocked("Staged tree differs from the replayed review patch")
        before = git(root, "rev-parse", "HEAD")
        store.put("worktrees", ident(key), {**rec, "publishing": True})  # ends code_task continuation
        try:
            git(root, "commit", "-m", title)
        except Exception:
            _undo_publishing(store, key, rec, root, before)
            raise
        commit = git(root, "rev-parse", "HEAD")
        git(root, "push", "-u", "origin", rec["branch"], timeout=180)
        store.put("worktrees", ident(key), {**rec, "publishing": True, "published": commit})
        url = checked([*gh, "pr", "create", "--head", rec["branch"], "--title",
                       title, "--body", body, "--draft"], cwd=root, timeout=120).strip()
        return {"commit": commit, "pull_request": url, "draft": True}


def _undo_publishing(store, key, rec, root, before):
    """Clear the publishing mark only when HEAD proves nothing was committed; else it stays,
    so continuation remains refused until the owner reconciles the worktree."""
    try:
        unchanged = git(root, "rev-parse", "HEAD") == before
    except Exception:  # noqa: BLE001 - unknown HEAD: keep the mark
        unchanged = False
    if unchanged:
        store.put("worktrees", ident(key), rec)


def preview_worktree(store: Store, key: str):
    rec = store.get("worktrees", ident(key))
    if not rec:
        raise Blocked("Unknown worktree")
    root = Path(rec["path"]).resolve(strict=True)
    with store.transaction("git-" + digest(rec["project"])[:24]), work_lock(store, "worktree-" + digest(key)[:24]):
        try:
            _check_review_paths(root)
        except Blocked:
            return {"worktree": key, "digest": None, "diff": "", "verification_status": "protected_files"}
        git(root, "add", "--all")
        diff = git(root, "diff", "--cached", "--binary")
        if len(diff) > 100_000:
            raise Blocked("Diff too large for safe chat review; inspect manually")
        from .patch_review import review_questions
        result = {"worktree": key, "digest": digest(diff), "diff": diff,
                  "review_prompts": review_questions(diff)}
        try:
            result["verification_status"] = check_worktree_evidence(store, key, root)
        except Blocked:
            result["verification_status"] = "stale_or_unresolved"
        if rec.get("learning_update"):
            receipt = store.get("learning_evaluations", rec["learning_update"], {})
            result["learning"] = {"update": rec["learning_update"],
                                  "paired_evaluation_passed": receipt.get("passed", False),
                                  "candidate_sha256": receipt.get("candidate_sha256", ""),
                                  "case_digest": receipt.get("case_digest", "")}
        return result


def check_test_request(argv, timeout):
    """Validate an approved test command without running it (also run in preflight)."""
    if not argv or not all(isinstance(v, str) and "\0" not in v for v in argv):
        raise ValueError("Expected test argv")
    if type(timeout) is not int or not 1 <= timeout <= 3600:
        raise ValueError("Invalid test timeout")


def test_worktree(store: Store, key: str, argv: list[str], timeout: int = 300):
    """Run an explicitly approved test inside the operator-approved isolated test runtime."""
    rec = store.get("worktrees", ident(key))
    if not rec:
        raise Blocked("Unknown worktree")
    check_test_request(argv, timeout)
    root = Path(rec["path"]).resolve(strict=True)
    from .managed_code import approved_test
    from uuid import uuid4
    with work_lock(store, "worktree-" + digest(key)[:24]):
        from .coding_checks import snapshot
        before = snapshot(root, git)
        store.put("worktree_checks", key, {**before, "passed": False, "status": "checking"})
        result = approved_test(store, root, argv, timeout=timeout, limit=4_000_000)
        trace = store.root / "code_runs" / key / ("test-" + uuid4().hex + ".json")
        from .storage import write_json
        stable = before == snapshot(root, git)
        receipt = {**before, "passed": stable and result.code == 0, "evidence": str(trace),
                   "worktree_unchanged_during_tests": stable}
        write_json(trace, {**receipt, "argv": argv, "exit_code": result.code,
                           "stdout": result.stdout, "stderr": result.stderr,
                           "head": git(root, "rev-parse", "HEAD"),
                           "status": git(root, "status", "--porcelain")})
        store.put("worktree_checks", key, receipt)
        if not stable:
            raise Blocked("Worktree changed during independent tests; evidence preserved")
        return {**receipt, "exit_code": result.code,
                "stdout": result.stdout[-6000:], "stderr": result.stderr[-6000:],
                "scientifically_validated": False}
