"""Registered Git projects, isolated worktrees and reviewed publication."""
from __future__ import annotations

import re
from pathlib import Path
from .process import checked
from .storage import Blocked, Store, ident, digest


def git(root: Path, *args: str, timeout=60):
    return checked(["git", "-C", str(root), *args], timeout=timeout).strip()


def register_project(store: Store, project: str, directory: str):
    key = ident(project)
    path = Path(directory).expanduser().resolve(strict=True)
    if not path.is_dir() or Path(git(path, "rev-parse", "--show-toplevel")).resolve() != path:
        raise Blocked("Register the root of an existing Git repository")
    rec = {"id": key, "path": str(path), "head": git(path, "rev-parse", "HEAD")}
    with store.transaction("projects"):
        old = store.get("projects", key)
        if old and old["path"] != rec["path"]:
            raise Blocked("Project path already registered")
        store.put("projects", key, rec)
    return rec


def prepare_worktree(store: Store, project: str, task_id: str):
    project, task_id = ident(project), ident(task_id)
    rec = store.get("projects", project)
    if not rec:
        raise Blocked("Register the repository first")
    repo = Path(rec["path"]).resolve(strict=True)
    key = "w-" + digest([project, task_id])[:40]
    branch = "amazonia/" + key
    path = store.root / "worktrees" / key
    with store.transaction("git-" + digest(project)[:24]):
        old = store.get("worktrees", key)
        if old:
            if not path.is_dir():
                raise Blocked("Missing recorded worktree; reconcile")
            if git(path, "symbolic-ref", "--short", "HEAD") != branch:
                raise Blocked("Worktree branch changed; reconcile")
            return old
        if path.exists():
            raise Blocked("Unregistered worktree path; reconcile")
        path.parent.mkdir(parents=True, exist_ok=True)
        base = git(repo, "rev-parse", "HEAD")
        git(repo, "worktree", "add", "-b", branch, str(path), base)
        record = {"id": key, "project": project, "path": str(path),
                  "branch": branch, "base": base}
        store.put("worktrees", key, record)
        return record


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
    with store.transaction("git-" + digest(rec["project"])[:24]), store.transaction("worktree-" + digest(key)[:24]):
        if git(root, "symbolic-ref", "--short", "HEAD") != rec["branch"]:
            raise Blocked("Unexpected branch")
        # The preview stages files, after which digest binds the exact contents.
        current = git(root, "diff", "--cached", "--binary")
        if not current or digest(current) != expected_diff:
            raise Blocked("Staged diff changed or empty; re-review")
        from .learning_assets import check_publishable
        check_publishable(store, rec)
        origin = git(root, "remote", "get-url", "origin")
        if not re.fullmatch(r"(https://github\.com/|git@github\.com:)[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+(?:\.git)?", origin):
            raise Blocked("Expected a GitHub origin")
        # Exclude common secret locations even if staged by a user.
        names = git(root, "diff", "--cached", "--name-only", "-z").split("\0")
        for name in names:
            if not name:
                continue
            # Entire's extension and sessions are development evidence, not code.
            sensitive = {"secrets", ".ssh", ".aws", ".git", ".venv",
                         ".pi", ".egin", ".entire", ".amazonia", "node_modules"}
            biological = (".fastq", ".fq", ".bam", ".cram", ".bcf", ".vcf",
                          ".fasta", ".fastq.gz", ".fq.gz", ".vcf.gz",
                          ".fa", ".fna", ".h5ad", ".h5", ".rds",
                          ".parquet", ".sqlite", ".db")
            if any(p in sensitive or p.startswith(".env") or
                   p.endswith((".pem", ".key", ".sif", ".p12")) or
                   p.lower().endswith(biological)
                   for p in Path(name).parts):
                raise Blocked(f"Protected development, credential or research data staged: {name}")
        from .managed_clients import client_command
        gh = client_command(store.root, "gh")
        if not gh:
            raise Blocked("GitHub CLI is missing. Run amazonia setup github before publishing.")
        git(root, "commit", "-m", title)
        commit = git(root, "rev-parse", "HEAD")
        git(root, "push", "-u", "origin", rec["branch"], timeout=180)
        url = checked([*gh, "pr", "create", "--head", rec["branch"], "--title",
                       title, "--body", body, "--draft"], cwd=root, timeout=120).strip()
        return {"commit": commit, "pull_request": url, "draft": True}


def preview_worktree(store: Store, key: str):
    rec = store.get("worktrees", ident(key))
    if not rec:
        raise Blocked("Unknown worktree")
    root = Path(rec["path"]).resolve(strict=True)
    with store.transaction("git-" + digest(rec["project"])[:24]), store.transaction("worktree-" + digest(key)[:24]):
        git(root, "add", "--all")
        diff = git(root, "diff", "--cached", "--binary")
        if len(diff) > 100_000:
            raise Blocked("Diff too large for safe chat review; inspect manually")
        result = {"worktree": key, "digest": digest(diff), "diff": diff}
        if rec.get("learning_update"):
            receipt = store.get("learning_evaluations", rec["learning_update"], {})
            result["learning"] = {"update": rec["learning_update"],
                                  "paired_evaluation_passed": receipt.get("passed", False),
                                  "candidate_sha256": receipt.get("candidate_sha256", ""),
                                  "case_digest": receipt.get("case_digest", "")}
        return result


def test_worktree(store: Store, key: str, argv: list[str], timeout: int = 300):
    """Run an explicitly approved test inside the operator-approved isolated test runtime."""
    rec = store.get("worktrees", ident(key))
    if not rec:
        raise Blocked("Unknown worktree")
    if not argv or not all(isinstance(v, str) and "\0" not in v for v in argv):
        raise ValueError("Expected test argv")
    if type(timeout) is not int or not 1 <= timeout <= 3600:
        raise ValueError("Invalid test timeout")
    root = Path(rec["path"]).resolve(strict=True)
    from .managed_code import approved_test
    from uuid import uuid4
    with store.transaction("worktree-" + digest(key)[:24]):
        result = approved_test(store, root, argv, timeout=timeout, limit=4_000_000)
        trace = store.root / "code_runs" / key / ("test-" + uuid4().hex + ".json")
        from .storage import write_json
        write_json(trace, {"argv": argv, "exit_code": result.code,
                           "stdout": result.stdout, "stderr": result.stderr,
                           "head": git(root, "rev-parse", "HEAD"),
                           "status": git(root, "status", "--porcelain")})
        return {"passed": result.code == 0, "exit_code": result.code,
                "stdout": result.stdout[-6000:], "stderr": result.stderr[-6000:],
                "evidence": str(trace), "scientifically_validated": False}
