# AMAZONIA migration: one Egin harness

Status: draft migration, not a production cutover. Decision: remove Deep Agents,
LangGraph and Pi as agent engines; use Egin for Core, project workers and
optional independent evidence review. Existing integrations remain operational
on main while the replacement is completed. No permanent dual-harness mode.

## Separation of responsibilities

- Egin: reasoning, model tool calls, context and durable session continuation.
- AMAZONIA: immutable research campaigns, registered project ownership,
  trusted terminal approval, scoped capabilities, HPC transport, SLURM
  reconciliation, input checksums, independent scientific QC, Obsidian,
  resource enforcement and experimental promotion.
- One active owner per project. Multiple jobs do not imply multiple agents.
  Temporary review or investigation helpers are optional and bounded.
- Workers sleep between meaningful external events. No model polling and
  no persistent agent on a login node.

## First implementation slice

* Pin Egin at 72cf605ab91258336009d7f9c59a16310ea58330.
* Use its step command and AMAZONIA atomic state instead of a shared SQLite
  database. Persist the intent before a step; a lost or interrupted step
  is not automatically replayed.
* Egin currently exposes bash even in minimal tool mode. A small upstream
  source patch adds external-only tool mode, suppresses built-in specs,
  blocks fabricated tool names at dispatch, and avoids unrelated provider
  metadata lookups. Build and independently test the patch before registering
  the binary. The patch is not an OS sandbox or an attestation.
* A token-authenticated, ephemeral localhost MCP bridge exposes typed,
  explicitly registered Python functions; there is no arbitrary RPC or
  model-accessible approval/execute endpoint. No provider key is stored in
  agent configuration. Ollama Cloud/local use the chat-completions protocol.
* The prototype is intentionally not routed from the production CLI or
  existing worker dispatch yet. Mocked protocol tests do not prove actual
  Egin behavior, Windows execution, provider compatibility, or HPC recovery.

## Cutover sequence and gates

1. Build the pinned patched Egin on supported platforms. Verify actual
   external-only behavior with a mock model server, including malicious
   unlisted bash/read/write/tool_call/ask_user calls and interrupted steps.
   Validate binary provenance, installation, Ollama tool calling and
   resource accounting. No automatic fallback to the host shell.
2. Replace the Core graph with EginSession and the existing seven scoped
   tools. Keep exact terminal fingerprint approval and project-focus receipts.
   Implement independent evidence review as an optional bounded Egin run.
   Preserve conversation evidence; do not silently import old graph state.
3. Replace both Pi paths with the same Egin harness and existing managed
   workspace tools. Keep worktree isolation, approved offline tests and
   technical/scientific acceptance separation. Validate remote compute-node
   execution and all old installation/onboarding/deployment contracts.
4. Remove legacy agent dependencies, Pi extension and installation logic,
   legacy tests and misleading status strings after replacement coverage.
   There must be no production import or execution path into either old
   harness. Reconcile existing active campaigns; no silent upgrade.
5. Add a project registry of durable worker sessions, event delivery with
   acknowledgements, bounded retry and wake-up. Verify duplicate events,
   concurrent projects, SSH loss, unknown scheduler outcomes, and restart.
6. Connect evaluation/evolution to isolated candidates and protected,
   held-out checks. Egin's native profile evolution is a reference, not an
   authorization mechanism. Regressions must prevent promotion, even if
   training scores improve. No live evolution without independently enforced
   ceilings and evaluator isolation.

## Acceptance

All existing scientific and execution invariants remain mandatory. Use
mock-provider end-to-end tests and real authorized compute-node smoke tests
before switching main. The current prototype uses conservative 32k context
and fixed step/time limits; provider usage and hard dollar accounting are
not established. Summarization is off in this first slice to avoid extra
unaccounted model calls. Measure before tuning. On-disk traces remain private.
