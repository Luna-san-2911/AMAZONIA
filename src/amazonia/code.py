"""Bounded Pi one-shot worker and Git worktree operations.

Managed Pi edits ordinary files in a registered worktree using narrow tools.
Independent tests run in disposable offline containers. A separately vetted
operator wrapper may expose the full Pi shell; tool selection by itself is
not an OS sandbox. There is no fallback to unrestricted host execution.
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


def pi_worker(store: Store, *, project: str, task_id: str, objective: str,
              write: bool = False, model: str = "", timeout: int = 600,
              capture_entire: bool = False, preflight_tests=None,
              preflight_timeout: int = 180, max_preflight_repairs: int = 1):
    """Develop in an isolated worktree and independently gate completion.

    Optional tests run inside the operator's verified Pi sandbox under the
    *same total* approved walltime as the coding task, not after a new budget.
    These tests do not substitute for host/HPC or scientific validation.
    """
    if not objective.strip() or len(objective) > 40000 or type(timeout) is not int or not 1 <= timeout <= 3600:
        raise ValueError("Invalid bounded coding task")
    tests = validate_preflight(preflight_tests)
    if type(preflight_timeout) is not int or not 1 <= preflight_timeout <= 1200:
        raise ValueError("Invalid bounded preflight timeout")
    if type(max_preflight_repairs) is not int or not 0 <= max_preflight_repairs <= 3:
        raise ValueError("At most three sandbox repair rounds are allowed")
    repair_seconds = (90 * max_preflight_repairs) if tests else 0
    if tests and timeout - preflight_timeout - repair_seconds < 30:
        raise ValueError("Reserve sufficient time for Pi coding, repairs and preflight")
    work = prepare_worktree(store, project, task_id)
    root = Path(work["path"])
    wrapper = os.environ.get("AMAZONIA_PI_SANDBOX")
    if wrapper and (not Path(wrapper).is_absolute() or not os.access(wrapper, os.X_OK)):
        raise Blocked("Invalid configured Pi sandbox")
    if not wrapper and capture_entire:
        raise Blocked("Entire capture requires an operator-validated wrapper")
    from .installation import pi_command
    pi = pi_command(store)
    tools = "read,grep,find,ls,bash,edit,write" if write else "read,grep,find,ls,bash"
    from .entire import capture_settings
    capture = capture_settings(store, work, enabled=capture_entire)
    argv = [*pi, "--mode", "json", "--no-extensions",
            "--no-skills", "--no-prompt-templates", "--no-themes",
            "--no-context-files", "--tools", tools]
    if capture_entire:
        argv += capture["argv"]
    else:
        argv.append("--no-session")
    if model:
        argv += ["--model", model]
    if tests:
        # Pi may iteratively fix these checks inside the OS sandbox. The
        # independent postflight prevents unsupported claims of passing tests.
        import shlex
        checks = "\n".join("  " + shlex.join(test) for test in tests)
        objective += (
            "\n\nApproved pre-submission sandbox checks (argv, no shell evaluation):\n"
            + checks
            + "\nRun the appropriate tests in the sandbox, inspect failures, "
              "repair code and rerun them within the approved task budget. "
              "Do not claim success without passing evidence. Do not submit "
              "any batch jobs or run tests against production input data.")
    if not wrapper:
        from .managed_code import managed_pi
        return managed_pi(store, work, pi, objective=objective, write=write,
                          model=model, tests=tests, timeout=timeout,
                          preflight_timeout=preflight_timeout, repairs=max_preflight_repairs)
    argv += ["--", objective]
    from .telemetry import report_event
    import time
    from uuid import uuid4
    started = time.monotonic()
    run_limit = timeout - preflight_timeout - repair_seconds if tests else timeout
    try:
        result = run([wrapper, str(root), *argv], cwd=root, timeout=run_limit,
                     limit=8_000_000)
    except (Blocked, OSError):
        report_event(store, "code_task", work["id"], status="execution_error",
                     metrics={"elapsed_seconds": round(time.monotonic() - started, 4)})
        raise
    trace = store.root / "code_runs" / work["id"] / "events.jsonl"
    atomic_bytes(trace, result.stdout.encode("utf-8"))
    if result.code:
        report_event(store, "code_task", work["id"], status="failed",
                     metrics={"exit_code": result.code,
                              "elapsed_seconds": round(time.monotonic() - started, 4)})
        raise Blocked("Pi failed; worktree and trace preserved")
    final, errors = [], []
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
        report_event(store, "code_task", work["id"], status="invalid_response",
                     metrics={"elapsed_seconds": round(time.monotonic() - started, 4)})
        raise Blocked("Pi did not return a confirmed assistant result; inspect saved trace")
    preflight = None
    if tests:
        from .storage import write_json
        # Reserve test time up front and ensure each repair consumes only its
        # approved portion. The full task deadline is never extended.
        deadline = started + timeout
        test_round_budget = max(1, preflight_timeout // (max_preflight_repairs + 1))
        for round_number in range(max_preflight_repairs + 1):
            receipt_path = store.root / "code_runs" / work["id"] / (
                "preflight-" + uuid4().hex + ".json")
            test_deadline = min(deadline, time.monotonic() + test_round_budget)
            checks = []
            for test in tests:
                remaining = int(test_deadline - time.monotonic())
                if remaining < 1:
                    checks.append({"argv": test, "passed": False,
                                   "error": "preflight time budget exhausted"})
                    break
                try:
                    outcome = run([wrapper, str(root), *test], cwd=root,
                                  timeout=remaining, limit=1_000_000)
                    checks.append({"argv": test, "passed": outcome.code == 0,
                                   "exit_code": outcome.code,
                                   "stdout": outcome.stdout[-3000:],
                                   "stderr": outcome.stderr[-3000:]})
                except (Blocked, OSError) as exc:
                    checks.append({"argv": test, "passed": False,
                                   "error": str(exc)[:1000]})
                if not checks[-1]["passed"]:
                    break
            passed = len(checks) == len(tests) and all(c["passed"] for c in checks)
            preflight = {"passed": passed, "checks": checks,
                         "git_head": git(root, "rev-parse", "HEAD"),
                         "git_status": git(root, "status", "--porcelain"),
                         "repair_round": round_number,
                         "note": "Isolated local checks; not production or scientific QC"}
            write_json(receipt_path, preflight)
            preflight["evidence"] = str(receipt_path)
            report_event(store, "code_preflight", work["id"],
                         status="passed" if passed else "failed",
                         metrics={"checks_run": len(checks),
                                  "repair_round": round_number,
                                  "elapsed_seconds": round(time.monotonic() - started, 4)})
            if passed:
                break
            if round_number >= max_preflight_repairs:
                raise Blocked("Sandbox preflight failed after bounded repair attempts; evidence preserved")
            remaining_task = int(deadline - time.monotonic())
            if remaining_task < 2:
                raise Blocked("Sandbox repair task walltime exhausted; evidence preserved")
            failed_checks = [x for x in checks if not x["passed"]]
            import shlex
            feedback = "\n".join(
                "argv: " + shlex.join(x["argv"])
                + "\nexit: " + str(x.get("exit_code"))
                + "\nerror: " + (x.get("stderr") or x.get("stdout") or x.get("error") or "")[-2000:]
                for x in failed_checks
            )
            correction = ("The independently run, approved sandbox checks failed. "
                          "Repair only the authorized worktree and re-run tests; do not "
                          "alter the scientific objective, submit Slurm jobs or install "
                          "unapproved software. Failures:\n" + feedback)
            repair_limit = min(90, remaining_task - 1)
            repaired = run([wrapper, str(root), *argv[:-1], correction],
                           cwd=root, timeout=repair_limit, limit=8_000_000)
            repair_trace = store.root / "code_runs" / work["id"] / (
                "repair-" + str(round_number + 1) + "-" + uuid4().hex + ".jsonl")
            atomic_bytes(repair_trace, repaired.stdout.encode("utf-8"))
            if repaired.code:
                raise Blocked("Sandbox correction failed; repair trace and preflight preserved")
            correction_final = []
            correction_error = False
            for line in repaired.stdout.splitlines():
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                if event.get("type") == "message_end":
                    message = event.get("message", {})
                    if message.get("role") == "assistant":
                        correction_error = correction_error or message.get("stopReason") in {"error", "aborted"}
                        correction_final.extend(x.get("text", "") for x in message.get("content", [])
                                                if x.get("type") == "text")
            if correction_error or not correction_final:
                raise Blocked("Sandbox correction has no confirmed Pi result")
            final = correction_final
    report_event(store, "code_task", work["id"], status="completed",
                 metrics={"elapsed_seconds": round(time.monotonic() - started, 4),
                          "event_bytes": len(result.stdout.encode("utf-8")),
                          "captured_entire": int(capture_entire)})
    return {"worktree": work, "summary": "\n".join(final)[-12000:],
            "status": git(root, "status", "--short"),
            "diff_stat": git(root, "diff", "--stat"),
            "trace": str(trace), "scientifically_validated": False,
            "preflight": preflight,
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
    if wrapper and (not Path(wrapper).is_absolute() or not os.access(wrapper, os.X_OK)):
        raise Blocked("Invalid configured Pi sandbox")
    from uuid import uuid4
    with store.transaction("worktree-" + digest(key)[:24]):
        if wrapper:
            result = run([wrapper, str(root), *argv], cwd=root, timeout=timeout, limit=4_000_000)
        else:
            from .managed_code import offline_test
            result = offline_test(store, root, argv, timeout=timeout, limit=4_000_000)
        trace = store.root / "code_runs" / key / ("test-" + uuid4().hex + ".json")
        from .storage import write_json
        write_json(trace, {"argv": argv, "exit_code": result.code,
                           "stdout": result.stdout, "stderr": result.stderr,
                           "head": git(root, "rev-parse", "HEAD"),
                           "status": git(root, "status", "--porcelain")})
        return {"passed": result.code == 0, "exit_code": result.code,
                "stdout": result.stdout[-6000:], "stderr": result.stderr[-6000:],
                "evidence": str(trace), "scientifically_validated": False}
