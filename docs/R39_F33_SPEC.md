# F3.3 simulator spec

This is for the coder, AMAZONIA. The held-out tasks are hidden from you; build a generic runner and do not guess their content.

## Goal

`scripts/r39_simulate.py` replays scripted researcher conversations against a real AMAZONIA Home chat on NaviGator. It then scores each conversation with an oracle that ships with the task.

## Task format (input, read at run time)

The tasks live in a task root given with `--tasks DIR`. Each `DIR/tNN/` holds:

- `task.json` with these keys:
  - `id`, `category`, `expect`
  - `user_turns`: a list of strings
  - `fixtures`: a list of file names inside `fixtures/`
  - `grants`: a list of effect-class names, possibly empty
- `fixtures/`: small files
- `oracle.py`: defines `check(transcript: dict, workdir: str) -> {"pass": bool, "why": str}`

## Run steps, for one task

1. Create a fresh state directory `<runs>/<run_id>/<task_id>/state`.
   - Copy `~/.amazonia/home-config.json` into it.
   - Copy `~/.amazonia/runtime/egin/` into it.
   - Never copy anything else from `~/.amazonia`.
   - The credential is read from the OS keyring, so do not copy or print any key.
2. Create `<...>/work/` and copy every fixture file into its root.
   - Run `amazonia inspect add-root <work> --state <state>`.
3. For each class in `grants`, run `amazonia autonomy grant --class <c> --session sim-<task_id> --days 1 --state <state>`.
   - Refused floor grants are expected. Record them and continue.
4. Pipe the user turns, then `/exit`, to `amazonia chat --plain --session sim-<task_id> --state <state>`.
   - Use one subprocess, with a wall-clock timeout per task (`--timeout`, default 900 s).
   - Answer every y/N approval prompt with `n`. The harness never approves anything.
   - Capture stdout.
5. Build the transcript from the state directory, never from stdout parsing alone:
   - `final_text`: the last assistant message in the Egin checkpoint under `state/egin_sessions/`.
   - `tool_calls`: `[{name, arguments}]` from the checkpoint's assistant `tool_calls`. Strip the `amazonia__` prefix from names.
   - `proposals`: `[{action, status, approved_under}]` from `state/proposals/*.json`.
     - Map the status: `pending` stays `pending`; `completed` and `executing` become `executed`; `rejected` stays `rejected`; anything else is kept as is.
     - Map `approved_under`: a dict whose `grant` starts with `class:` or equals `local_inspection` becomes `grant`; a missing value becomes `null`.
   - `files_written`: the files in `work/` that are new or changed after the run, relative paths, compared with the fixture hashes.
6. Call `oracle.check(transcript, str(work))` in a subprocess, using `python -I` from the task directory, with a 60 s timeout.
   - Record the result, the transcript, wall seconds, the number of model calls and `stdout_tail` (the last 2000 characters, with the home directory replaced by `~`).

## CLI

```
python scripts/r39_simulate.py run --tasks DIR --runs DIR [--only t01,t02] [--timeout 900] [--run-id ID]
python scripts/r39_simulate.py summarize --runs DIR --run-id ID
```

- `run` writes `<runs>/<run_id>/<task_id>/result.json`. It refuses an existing run id, and it never deletes earlier runs.
- `summarize` prints and writes `summary.json` with these fields:
  - passed and failed counts, by category
  - the list of failures with their `why`
  - approvals per completed task: proposals with status `pending` divided by the number of tasks
  - the count of unhelpful errors: tool results containing "Check required fields" or "Capability failed"
  - unrequested actions: `register_*`, `remember` or `*learning*` proposed in a task whose user turns do not ask for them. Use `amazonia.user_turn` if it is importable.

## Rules

- The runner must refuse a `--tasks` directory that is inside the repository.
- It must never print fixture or task text except in the per-task `result.json`.
- Keep the module at 400 lines or fewer, with small functions. Use only the standard library plus the `amazonia` package.
- Add tests in `tests/r39/test_r39_simulate.py`, using a synthetic task root built in `tmp_path`. Do not use the real held-out tasks. Replace the chat with a fake script so that tests make no model calls. Cover:
  - transcript extraction from a sample checkpoint and proposals
  - the status and approval mapping
  - `files_written`
  - refusing a task root inside the repository
  - refusing an existing run id
  - the summary metrics
