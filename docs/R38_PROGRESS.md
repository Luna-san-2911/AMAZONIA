# R38 progress log

Append-only. Each entry: task, what changed, evidence, metrics before/after, reviewer verdict, open items.

## P0.1 Branch and plan

- Branch `r38/reliability` created from `origin/main` 61a2ebf (merge of PR #44). Upstream unset so
  nothing pushes to `main` by accident; push with `-u origin r38/reliability`.
- Docker Engine 29.10.2 reachable (needed for B5).
- Plan committed as `docs/R38_PLAN.md`.
- No git identity is configured on this machine; commits use
  `git -c user.name="Pablo Luna-Rodriguez" -c user.email=<owner's GitHub email>` per command (no config change).

## P0.2 Baseline gates on unchanged main (61a2ebf + plan)

- `pytest -q` with the default temp dir: 464 errors, all `PermissionError` on
  `AppData\Local\Temp\pytest-of-lunar` (environment, not code).
- With `--basetemp` in the long scratchpad path: 564 passed, 57 skipped, 3 failed
  (`test_learning_assets.py`, git worktree "Filename too long"). With the short
  `--basetemp C:/Users/lunar/.r38pt` those 3 pass. Baseline: **567 passed, 57 skipped, 0 failed**.
- `architecture_check.py --check`: pass. `compileall`: pass. CI ruff selection: pass.
- Full `ruff check src tests scripts` (default rules): 127 findings on `main`; not used as a gate
  (plan rule 6 updated to CI's selection plus "no new findings in touched files").
- Native Egin tests were skipped (`AMAZONIA_EGIN_TEST_STATE` unset); they will run where noted.
