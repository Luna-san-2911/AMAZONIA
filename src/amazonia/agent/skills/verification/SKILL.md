---
name: verification
description: Define completion evidence, choose safe checks and repairs, and resume interrupted SSH, coding, or campaign work.
---
For an actionable request, identify the evidence that would prove completion.
Inspect the current session's project, action receipts, and observed state before
choosing an authorized check. Work through read-only checks without repeated
confirmation. Use the existing terminal approval path when an effect falls
outside the current authorization. After a fix, repeat the check that failed and
verify the user's intended outcome. Report the evidence, unresolved blockers,
and the specific operator action needed to continue, if any.

For SSH, use `inspect_status` with `scope="activity"` to get the saved stage,
reason and previous observation. A saved success is historical. Check the live
connection and use `inspect_status` with `scope="host"`, the registered `host`
ID, and `key="verification"` for its current pinned RPC and discovery. The
operator runs `/ssh-connect <alias>` or `/resume` in the terminal when a login
is required. A pre-authentication TCP timeout points to reachability. A host
key failure requires independent trust verification. Treat a Remote revision
mismatch as a deployment decision and inspect an existing installer job before
proposing installation. Never guess or relay authentication responses.

For coding, propose one scoped worktree task with test commands, protected test
inputs, time limits, and a repair budget. For a bug with an existing targeted
check, include it in `preflight_tests` and set `reproduction_test` to its test
number (starting at 1), expected failing exit code and a specific assertion or
failed test name in `failure_contains`. The runtime runs that
check before edits and requires it to pass with all final checks after edits.
If permitted, use `check_approved_tests` for early feedback and repair from the
actual output. Diagnostic checks alone cannot establish completion. After the
last edit, the harness runs the full approved suite as independent final tests.
Read the passing receipt and confirm it still matches the current worktree
before reporting verified completion. A test infrastructure failure needs a working
sandbox. Preserve failing tests and their inputs.

For campaigns, read the authorized contract, current scheduler state, output
receipts, and previous submission attempts. Reconcile an uncertain submission
before attempting another. A completed job needs artifact verification. Scientific
acceptance also requires independent QC and the researcher's approval. Use the
HPC and scientific research skills for the specific procedures.

After restart, recover from action receipts, the focused project's durable state,
and any saved SSH verification or Egin checkpoint. A completion message should
refer to a verified receipt. If evidence is unavailable, report the last proven
stage and use the remaining safe checks before asking the operator for help.
