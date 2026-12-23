"""Independent verification, stable source receipts and failure classification."""
import re
import time
from uuid import uuid4

from .workspace_paths import verification_digest
from .patch_review import require_patch, review_patch
from .acceptance import inspect_outputs
from .storage import Blocked, write_json
from .telemetry import report_event


def snapshot(root, git):
    return {"worktree_sha256": verification_digest(root), "git_head": git(root, "rev-parse", "HEAD")}


def require_current(root, receipt, git):
    if not receipt or not receipt.get("passed") or any(
            receipt.get(k) != v for k, v in snapshot(root, git).items()):
        raise Blocked("Missing or stale verification evidence; re-run the approved tests")

    require_patch(receipt)


def matches_failure(check, spec):
    if check.get("infrastructure_failure") or check.get("exit_code") != spec["exit_code"]:
        return False
    output = check.get("stdout", "") + "\n" + check.get("stderr", "")
    if re.search(r"(?im)^(?:E[ \t]+)?(?:ModuleNotFoundError:|ImportError:|SyntaxError:|IndentationError:|"
                 r"ERROR collecting |ERROR: file or directory not found|.*command not found$)", output):
        return False
    if "failure_contains" in spec:
        return spec["failure_contains"] in output
    # Legacy approvals have no signature. Require test failure evidence even then.
    return bool(re.search(r"(?m)^(?:AssertionError\b|FAILED |FAIL: |FAIL |.*\b[1-9]\d* failed\b)", output))


def test_round(approved_test, store, root, tests, deadline):
    checks = []
    for argv in tests:
        left = int(deadline - time.monotonic())
        if left < 1:
            checks.append({"argv": argv, "passed": False, "error": "Test time exhausted",
                           "infrastructure_failure": True})
            break
        try:
            result = approved_test(store, root, argv, timeout=left)
        except (Blocked, OSError) as exc:
            checks.append({"argv": argv, "passed": False, "error": str(exc)[:1000],
                           "infrastructure_failure": True})
            break
        check = {"argv": argv, "passed": result.code == 0, "exit_code": result.code,
                 "stdout": result.stdout[-3000:], "stderr": result.stderr[-3000:]}
        if result.code < 0 or result.code >= 125:
            check["infrastructure_failure"] = True
        checks.append(check)
        if result.code:
            break
    return checks


def independent_check(store, work, root, evidence, budget, index, end, protected, baseline,
                      reproduction, git, approved_test, *, attempt=None, regressions=(), outputs=()):
    if verification_digest(root, protected) != baseline:
        raise Blocked("Protected verification inputs changed before independent tests")
    before = snapshot(root, git)
    checks = test_round(approved_test, store, root, budget.tests, end)
    if verification_digest(root, protected) != baseline:
        raise Blocked("Protected verification inputs changed during independent tests")
    stable = snapshot(root, git) == before and before["git_head"] == work.get("base", before["git_head"])
    status = git(root, "status", "--porcelain")
    changed = not reproduction or (before["worktree_sha256"] != reproduction["worktree_sha256"] and bool(status))
    passed = len(checks) == len(budget.tests) and all(c["passed"] for c in checks)
    artifacts = inspect_outputs(root, regressions, outputs)
    passed = passed and all(item["passed"] for item in artifacts)
    patch = None
    if passed and stable and changed and "base" in work:
        patch = review_patch(root, evidence, work["base"])
        stable = snapshot(root, git) == before
        if reproduction and not patch:
            changed = False
    path = evidence / ("preflight-" + uuid4().hex + ".json")
    receipt = {**before, "attempt": attempt, "artifacts": artifacts, "patch": patch, "passed": passed and stable and changed, "checks": checks,
               "repair_round": index, "git_status": status, "verification_sha256": baseline,
               "worktree_unchanged_during_tests": stable, "evidence": str(path),
               "infrastructure_failure": any(c.get("infrastructure_failure") for c in checks)}
    if reproduction:
        receipt.update(reviewable_change_from_reproduction=changed,
                       reproduction_evidence=reproduction["evidence"])
    write_json(path, receipt)
    store.put("worktree_checks", work["id"], receipt)
    report_event(store, "code_preflight", work["id"], status="passed" if receipt["passed"] else "failed",
                 metrics={"checks_run": len(checks), "repair_round": index})
    if not stable:
        raise Blocked("Worktree changed during independent tests; evidence preserved")
    if passed and not changed:
        raise Blocked("Regression test passed without a reviewable worktree change; evidence preserved")
    return receipt
