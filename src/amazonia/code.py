"""Bounded Pi one-shot worker and Git worktree operations.

Pi's tool selection is not an OS sandbox. Write-capable executions require
an operator-installed isolation wrapper, configured outside the agent. The
wrapper receives workspace path followed by the command argv and must enforce
filesystem, network, credential and process limits. No fallback to raw Pi.
"""
from __future__ import annotations

import json
import os
import re
import shutil
from pathlib import Path
from .process import checked, run
from .storage import Blocked, Store, ident, contained, digest, atomic_bytes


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


def pi_worker(store: Store, *, project: str, task_id: str, objective: str,
              write: bool = False, model: str = "", timeout: int = 600,
              capture_entire: bool = False):
    if not objective.strip() or len(objective) > 40000 or not 1 <= timeout <= 3600:
        raise ValueError("Invalid bounded coding task")
    work = prepare_worktree(store, project, task_id)
    root = Path(work["path"])
    wrapper = os.environ.get("AMAZONIA_PI_SANDBOX")
    if not wrapper or not Path(wrapper).is_absolute() or not os.access(wrapper, os.X_OK):
        raise Blocked("Configure an operator-validated AMAZONIA_PI_SANDBOX executable before running Pi")
    pi = shutil.which("pi")
    if not pi:
        raise Blocked("Pi CLI is not installed")
    # No extensions, project-discovered context, or arbitrary tools. Skills
    # are selected by AMAZONIA and incorporated in the approved task.
    tools = "read,grep,find,ls,bash,edit,write" if write else "read,grep,find,ls,bash"
    from .entire import capture_settings
    capture = capture_settings(store, work, enabled=capture_entire)
    argv = [pi, "--mode", "json", "--no-extensions",
            "--no-skills", "--no-prompt-templates", "--no-themes",
            "--no-context-files", "--tools", tools]
    if capture_entire:
        # Explicit extension loading is allowed even with --no-extensions.
        argv += capture["argv"]
    else:
        argv.append("--no-session")
    if model:
        argv += ["--model", model]
    argv += ["--", objective]
    # Wrapper is an explicit trusted deployment prerequisite; it is not
    # generated/edited by the model. In particular, git metadata outside
    # the worktree may be mounted read-only by the wrapper.
    from .telemetry import append_event
    started = __import__("time").monotonic()
    try:
        result = run([wrapper, str(root), *argv], cwd=root, timeout=timeout,
                     limit=8_000_000)
    except (Blocked, OSError):
        append_event(store, "code_task", work["id"], status="execution_error",
                     metrics={"elapsed_seconds":
                              round(__import__("time").monotonic() - started, 4)})
        raise
    trace = store.root / "code_runs" / work["id"] / "events.jsonl"
    atomic_bytes(trace, result.stdout.encode("utf-8"))
    if result.code:
        append_event(store, "code_task", work["id"], status="failed",
                     metrics={"exit_code": result.code,
                              "elapsed_seconds": round(__import__("time").monotonic() - started, 4)})
        raise Blocked("Pi failed; worktree and trace preserved")
    final = []
    errors = []
    for line in result.stdout.splitlines():
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if ev.get("type") == "message_end":
            msg = ev.get("message", {})
            if msg.get("role") == "assistant":
                if msg.get("stopReason") in {"error", "aborted"}:
                    errors.append(msg.get("stopReason"))
                final.extend(x.get("text", "") for x in msg.get("content", [])
                             if x.get("type") == "text")
    if errors or not final:
        append_event(store, "code_task", work["id"], status="invalid_response",
                     metrics={"elapsed_seconds": round(__import__("time").monotonic() - started, 4)})
        raise Blocked("Pi did not return a confirmed assistant result; inspect saved trace")
    append_event(store, "code_task", work["id"], status="completed",
                 metrics={"elapsed_seconds": round(__import__("time").monotonic() - started, 4),
                          "event_bytes": len(result.stdout.encode("utf-8")),
                          "captured_entire": int(capture_entire)})
    return {"worktree": work, "summary": "\n".join(final)[-12000:],
            "status": git(root, "status", "--short"),
            "diff_stat": git(root, "diff", "--stat"),
            "trace": str(trace), "scientifically_validated": False,
            "development_capture": capture["status"]}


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
    with store.transaction("git-" + digest(rec["project"])[:24]):
        if git(root, "symbolic-ref", "--short", "HEAD") != rec["branch"]:
            raise Blocked("Unexpected branch")
        # The preview stages files, after which digest binds the exact contents.
        current = git(root, "diff", "--cached", "--binary")
        if not current or digest(current) != expected_diff:
            raise Blocked("Staged diff changed or empty; re-review")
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
                         ".pi", ".entire", ".amazonia", "node_modules"}
            biological = (".fastq", ".fq", ".bam", ".cram", ".bcf", ".vcf",
                          ".fasta", ".fastq.gz", ".fq.gz", ".vcf.gz",
                          ".fa", ".fna", ".h5ad", ".h5", ".rds",
                          ".parquet", ".sqlite", ".db")
            if any(p in sensitive or p.startswith(".env") or
                   p.endswith((".pem", ".key", ".sif", ".p12")) or
                   p.lower().endswith(biological)
                   for p in Path(name).parts):
                raise Blocked(f"Protected development, credential or research data staged: {name}")
        git(root, "commit", "-m", title)
        commit = git(root, "rev-parse", "HEAD")
        git(root, "push", "-u", "origin", rec["branch"], timeout=180)
        url = checked(["gh", "pr", "create", "--head", rec["branch"], "--title",
                       title, "--body", body, "--draft"], cwd=root, timeout=120).strip()
        return {"commit": commit, "pull_request": url, "draft": True}


def preview_worktree(store: Store, key: str):
    rec = store.get("worktrees", ident(key))
    if not rec:
        raise Blocked("Unknown worktree")
    root = Path(rec["path"]).resolve(strict=True)
    with store.transaction("git-" + digest(rec["project"])[:24]):
        git(root, "add", "--all")
        diff = git(root, "diff", "--cached", "--binary")
        if len(diff) > 100_000:
            raise Blocked("Diff too large for safe chat review; inspect manually")
        return {"worktree": key, "digest": digest(diff), "diff": diff}


def test_worktree(store: Store, key: str, argv: list[str], timeout: int = 300):
    """Run an explicitly approved test inside the same verified sandbox as Pi."""
    rec = store.get("worktrees", ident(key))
    if not rec:
        raise Blocked("Unknown worktree")
    if not argv or not all(isinstance(v, str) and "\0" not in v for v in argv):
        raise ValueError("Expected test argv")
    if type(timeout) is not int or not 1 <= timeout <= 3600:
        raise ValueError("Invalid test timeout")
    root = Path(rec["path"]).resolve(strict=True)
    wrapper = os.environ.get("AMAZONIA_PI_SANDBOX")
    if not wrapper or not Path(wrapper).is_absolute() or not os.access(wrapper, os.X_OK):
        raise Blocked("Configure the verified sandbox before running tests")
    from uuid import uuid4
    with store.transaction("worktree-" + digest(key)[:24]):
        result = run([wrapper, str(root), *argv], cwd=root, timeout=timeout,
                     limit=4_000_000)
        trace = store.root / "code_runs" / key / ("test-" + uuid4().hex + ".json")
        from .storage import write_json
        write_json(trace, {"argv": argv, "exit_code": result.code,
                           "stdout": result.stdout, "stderr": result.stderr,
                           "head": git(root, "rev-parse", "HEAD"),
                           "status": git(root, "status", "--porcelain")})
        return {"passed": result.code == 0, "exit_code": result.code,
                "stdout": result.stdout[-6000:], "stderr": result.stderr[-6000:],
                "evidence": str(trace), "scientifically_validated": False}
