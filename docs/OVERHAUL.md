# AMAZONIA architecture overhaul

## Baseline

The December 2026 baseline used the current checkout, including its existing local changes. The Windows regression set passed 199 tests. Ten tests were skipped for platform constraints and two POSIX staging fixtures were excluded from this Windows run. A separate run of the available `qwen3.5:4b` model passed 5 of 12 synthetic decision cases with a 60-second limit per case. Five timed out, and two missed the expected wording. These scores describe the named fixtures and environment.

| Area | Baseline capability | Confirmed gap |
| --- | --- | --- |
| Home and coding | One identity, eight typed Home capabilities, fingerprinted approvals, isolated Git worktrees, independent preflight and bounded repairs | Workers listed files and read or rewrote complete files. One approved diagnostic round was available during reasoning. |
| Reasoning and recovery | Pinned patched Egin, loopback capability bridge, durable checkpoints, `/work`, resumable SSH checks, and live terminal activity | All incomplete native steps required reconciliation. Progress came from dispatch events. Model text arrived after a completed turn. |
| Context and memory | Egin compaction, fixed 32,768-context configuration, project briefs, scoped Obsidian notes, independent development and behavioral stores, replay-safe imports | Each step started a process and serialized the checkpoint. Note queries used bounded literal scans. The vault lacked ranked conceptual retrieval. |
| Campaigns and resources | Immutable project grants, model-defined campaign plans, scheduler accounting, detached SLURM and tmux jobs, pinned Remote installation, independently accepted artifacts and QC | The five-owner project limit governs project controllers. General temporary reasoning workers need their own shared limit and scheduling contract. |
| Supervision and artifacts | Durable action and SSH receipts, CLI supervision, artifact registry, visualization and software environment skills | No shared Hub event interface, browser execution environment, or provider-aware inspection of local artifact contents in the Home loop. |
| Learning and delivery | Evidence-linked guidance, evaluated overlays, optional ShinkaEvolve, verified source builds and content-addressed Remote packages | Local scenarios and recovery fixtures are smaller than a competitive benchmark. Candidate prebuilt Egin binaries need compatible boundary patches and provenance. |

## Reference designs

- Antigravity demonstrates detached sessions, comparable browser evidence, and isolated workspaces for parallel work. AMAZONIA can apply these ideas using authorized Remotes and scoped worktrees. [Remote Agents](https://antigravity.google/docs/remote-agents/), [Browser use](https://antigravity.google/docs/browser/), [Dynamic Workflows](https://antigravity.google/docs/dynamic-workflows/)
- Claude Code documents a gather, act, and verify loop with tool feedback in the same reasoning session and independently scoped subagent context. The first integration target for AMAZONIA is the existing coding worker. [How Claude Code works](https://code.claude.com/docs/en/how-claude-code-works), [Subagent scope](https://code.claude.com/docs/en/sub-agents)
- Codex documents persistent threads, a client-facing event stream, and sandboxed tool execution. The transferable pattern is a single harness whose clients consume execution state and submit approval decisions. [Codex App Server](https://openai.com/index/unlocking-the-codex-harness/), [Codex sandbox](https://openai.com/index/inside-the-codex-sandbox/)
- Upstream Egin documents `serve`, replayable events, cancellation, SQLite-backed sessions, model profiles, vision and evaluation. The latest listed release during review was 0.1.6. AMAZONIA's verified build pins `72cf605ab912` with an external-tools-only patch. Upstream features require a separate compatibility test covering callback authorization, active-checkpoint migration, and replay guarantees before adoption. [Egin upstream](https://github.com/zaidmukaddam/egin), [Egin releases](https://github.com/zaidmukaddam/egin/releases)

## Implemented in this increment

Coding contexts use paginated path discovery, literal source and symbol search, numbered ranges, file-scoped Git diffs, recent Git history, exact edits, guarded moves, and digest-checked deletion. The original tools still support existing calls. Each mutation uses the existing workspace path and verification protections. The eight Home MCP schemas stay stable. New coding contexts receive the new tool surface through the existing `code_task` action.

A coding action can explicitly approve `exploration_seconds` from 1 to 300. The worker may choose up to eight command argument lists inside that budget. The managed Docker image must have a verified local identity. Each execution uses a disposable offline copy with network, CPU, memory, process, output, and timeout limits. Experiment output is diagnostic evidence. The independent approved preflight still runs on the final worktree with protected inputs. The approved sandbox wrapper remains available for fixed preflight commands.

When Egin returns a failed process result or is reaped after a timeout, the harness closes the old bridge and drains accepted requests. The harness can retry once within the current budget using a fresh bridge token when the failed step ran only explicitly marked read-only tools or made no tool calls. If the budget is exhausted, `/resume-turn` can continue from the saved checkpoint. A dispatched mutation or unclassified capability, malformed native trace, legacy in-flight record, or loss of ownership still requires reconciliation. `/work` shows the last recorded recovery reason.

The implementation shares the existing text reader, worktree protections, Docker snapshot, approval and evidence paths. No modules were removed during this increment. The current checkpoint record gains optional recovery metadata. Older records keep their existing interpretation.

## Reproduce the measurements

Run from the development checkout with its environment active.

```text
python scripts/benchmark_workspace.py --repeats 5
python scripts/evaluate_local.py qwen3.5:4b --timeout 60
python -m pytest -q tests/test_workspace_tools.py tests/test_code_preflight.py tests/test_egin_runtime.py tests/test_integrations.py
```

Set `AMAZONIA_EGIN_TEST_STATE` to a verified Egin installation for the native test cases. The workspace benchmark drives both tool surfaces through the capability boundary using the same synthetic source and independently checks the final bytes. It measures serialized arguments and replies and median local execution time. The model decision runner scores a separate set of scenarios.

The final Windows regression run passed 220 tests, with 10 platform skips and the same two POSIX staging cases excluded. The source distribution and wheel built successfully. Docker isolation tests checked command construction and snapshot scope with fixtures. Live Linux Docker and institutional infrastructure acceptance remain in the continuation plan.

| Workspace benchmark, five repetitions | Whole-file tools | Targeted tools |
| --- | ---: | ---: |
| Verified edits | 5/5 | 5/5 |
| Calls per edit | 3 | 3 |
| Request and reply bytes | 37,869 | 702 |
| Median local tool time | 17.73 ms | 185.95 ms |

The recursive search took longer on the Windows fixture. The targeted sequence reduced serialized data by about 98%. The benchmark excludes model latency, token usage and cost. For competitive evaluation, use the same supported model, inputs, time and intervention limits when comparing harnesses. For end-to-end comparisons, pin the native agent versions and models, publish exact resource budgets, and use independent graders on held-out tasks. Public benchmark scores are unmeasured for AMAZONIA. [SWE-bench](https://www.swebench.com/), [Terminal-Bench](https://www.tbench.ai/)

## Upgrade and rollback

Restart the Home CLI after updating the editable installation. Existing Home dialogs retain their model and capability bindings. Review outstanding approvals and reconcile uncertain operations before rollback. A pending exploration-enabled proposal requires a release that understands `exploration_seconds`. Keep its receipt and approve a compatible action if rolling back to an earlier release. The release procedure and Remote revision verification continue to apply. [Deployment and upgrades](DEPLOYMENT.md)

## Follow-on implementation

| Area | Available capability | Verification |
| --- | --- | --- |
| Obsidian | `rank:<terms>` searches a process-local FTS5 index for the selected project or shared Knowledge. Each returned source is reopened and checked against its indexed digest. `links:<vault-relative note>` shows unambiguous outgoing links and backlinks within that scope. | Scoped retrieval, stemming, authoritative edits, superseded notes and cross-project link exclusion are covered by synthetic fixtures. [SQLite FTS5 ranking](https://sqlite.org/fts5.html#the_bm25_function) |
| Crash recovery | A Home-local OS lease releases when its owning process exits. The bridge writes effect intent before calling an unclassified or mutating callback. A replacement owner resumes a recorded step without uncertain effects and keeps any step with recorded effects blocked for reconciliation. | Child-process termination tests cover both sides of the dispatch boundary. Existing shared Remote locks retain their separate ownership rules. |
| Delegation | `investigate_code` approves a bounded dependency graph against a pinned Git revision. `investigate_dossier` binds its graph to the exact digest of a scoped evidence packet. Read-only workers share five Home reasoning slots with coding work and individual dossier review. `/resume-investigation <proposal-id>` resumes the existing authorized batch. | Fixtures verify slot pressure, parallel work, dependent synthesis, persisted findings, reuse of completion receipts and rejection of changed dossier evidence. |
| Hub | `amazonia hub` starts an authenticated loopback view of approvals, sessions, active worker batches, cached projects and events. A browser can queue a message. `/hub-inbox` reviews it in the terminal and sends it as model input. | Local HTTP tests verify authentication, origin checks, scoped payloads and the approval boundary. A terminal test verifies that browser text beginning with an approval command reaches only the model. |
| Artifacts | `amazonia inspect-artifact <path> --preview` and worker tool `inspect_artifact` render supported image and PDF inputs locally. The separate `visual_review` action displays the exact endpoint, artifact digest, page, model and question for review before sending a reduced-resolution PNG through pinned Egin. | Image and PDF fixtures exercise the decoder. The actual pinned native resident server passed two-turn event replay and synthetic image delivery to a mock vision endpoint. The approval test verifies a changed source is rejected before transmission. [Pillow image handling](https://pillow.readthedocs.io/en/stable/reference/Image.html), [PDFium Python API](https://pypdfium2.readthedocs.io/en/stable/python_api.html) |

Install the optional decoders with `python -m pip install -e '.[agents,artifacts]'` in the Home environment. Run `tests/test_hub.py`, `tests/test_investigations.py`, `tests/test_artifact_inspection.py`, `tests/test_visual_review.py`, `tests/test_memory_retrieval.py`, `tests/test_egin_serve.py`, and `tests/test_egin_runtime.py` to reproduce the feature checks. To exercise actual local vision inference, run `python scripts/evaluate_visual_local.py qwen3.5:4b`. The PDF decoder runs with input, pixel, output, and time bounds in a helper process. Test hostile-document containment separately before accepting arbitrary external uploads.

The direct Ollama vision fixture returned `rectangle` in 31.9 seconds on `qwen3.5:4b`. The run used a generated image over loopback in temporary fixture state. It checks one visual routing and interpretation path.

The follow-on Windows regression run passed 244 tests, with 13 skipped and the same two POSIX staging cases excluded. The final wheel and source distribution built successfully. Separate Chrome and Edge attempts failed while starting their graphics processes in the managed Windows session. HTTP integration verified the Hub API and command boundary. Production browser interaction and responsive rendering still need acceptance in a working browser environment.

Restart a named chat after updating Home. Its Egin binding stays stable. The new local ownership marker applies to turns started by the new Home runtime. Legacy in-flight records and marked effects still require reconciliation. Before rollback, resolve outstanding investigation approvals and send or retain queued Hub messages for review. Vault Markdown and receipts are still the authoritative records.

## Continuation and acceptance

1. Exercise real Linux Docker isolation and timeout cleanup with synthetic data. Verify that an exploratory command cannot read a host sentinel, reach a network service, retain credentials, or change the canonical worktree. Run POSIX staging, detached tmux and simulated SLURM tests before Remote release.
2. Extend crash reconciliation to Remote controller ownership and native child lifecycle. Add provider status classification and backoff where the runtime provides reliable classifications. Retain scheduler reconciliation before reissuing submissions.
3. Compare persistent and stepped Egin using the same provider fixture and measure process overhead, event lag, checkpoint size, and recovery. Prove production approval and checkpoint compatibility before migrating chat. Test optional local embeddings against held-out Obsidian queries while keeping source and scope checks.
4. Validate temporary worker findings against independent evidence. Extend approved batches to site-scoped Remote workers while enforcing the same authority and capacity in each scope.
5. Add browser-side project controls through the same approval path, and test remote access only after choosing a trusted authentication and encryption deployment. Keep the CLI as a first-class client.
6. Validate vision compatibility for the remaining supported provider routes and test hostile-artifact containment. Add model-directed browser inspection in an isolated environment with reproducible screenshots. Headless Chrome on this managed Windows session failed to start its graphics process, and the browser control host was unavailable.
7. Run held-out software, HPC and scientific benchmarks. Measure verified completion, recovery, interventions, resource limits, latency and actual usage. Run authorized site acceptance on SSH, real scheduler accounting, shared storage, QC and rollback before claiming deployment readiness or competitive superiority.
