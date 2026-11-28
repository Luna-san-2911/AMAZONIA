# AMAZONIA

A local-first research and scientific software ecosystem for workstations and HPC clusters, with **Home** and **Remote** installation profiles from a single Python codebase.

**Status: preproduction alpha.** GitHub Actions tests mock SLURM; no real-cluster deployment, verified Pi OS sandbox, or native Entire/Engine connection has been certified.

## Agents and safeguards

- **Core**: Deep Agents / LangGraph conversation and orchestration; one user-facing command, `amazonia chat`.
- **Code**: Pi coding, isolated Git worktrees, explicit test and review workflows.
- **Scout**: Europe PMC / Crossref / GitHub metadata search and evidence-grounded methodological critique.
- **Evolution**: Home-owned ShinkaEvolve candidate exploration, bounded policies and independent validation.
- **Runtime**: approved resource contracts, deterministic Slurm jobs, durable state, afterany controller successors, compute-node Pi workers, immutable accepted artifacts, separately registered SHA256 source datasets, host-wide concurrency admission, Obsidian observations and scientific QC requirements.
- **Evidence and evolution**: privacy-minimized local event ledger, isolated approved ShinkaEvolve experiments, optional OS-scheduled evaluations and unverified candidate reports; never automatic promotion.
- **Task-dependent coordination**: prefer one agent; parallelize only independent tasks with an actual benefit, informed by [scaling research](https://arxiv.org/abs/2512.08296).

## Quick start — Home development

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -e ".[agents,test]"
python -m pytest -q
export AMAZONIA_MODEL="openai:YOUR_CONFIGURED_MODEL"
amazonia chat
```

Model credentials must be configured with your chosen provider. **Do not connect live HPC work or enable arbitrary coding until the site-specific safety prerequisites in [Deployment](docs/DEPLOYMENT.md) have been verified.** The `AMAZONIA_PI_SANDBOX` OS isolation executable is required for Pi and is not supplied here. Home's chat SQLite is local, never shared between compute nodes.

## References and acknowledgments

- [Deep Agents](https://github.com/langchain-ai/deepagents), [LangGraph](https://github.com/langchain-ai/langgraph), [Pi](https://github.com/earendil-works/pi): agent and coding integration targets.
- [ASCEND](https://github.com/jpliu168/ASCEND), [ResearchAgent](https://github.com/MingboHong/ResearchAgent): HPC orchestration design inspiration.
- [ShinkaEvolve](https://github.com/SakanaAI/ShinkaEvolve): directed program optimization.
- [PaperVizAgent](https://github.com/google-research/papervizagent): scientific figure planning and critique.
- [ScholarPeer](https://arxiv.org/abs/2601.22638): evidence-grounded scientific planning.
- [Entire](https://github.com/entireio/cli) and [LangSmith](https://www.langchain.com/langsmith): development and operational evidence.
- [Obsidian](https://obsidian.md/): human-readable research memory.

Acknowledgment does not imply endorsement, copied source code, or verified provider connectivity. See [Architecture](docs/ARCHITECTURE.md).

## Memory domains and review

AMAZONIA uses three distinct memory systems: **Obsidian for science**, **Entire/GitHub for development and researcher review**, and a **local behavior ledger** for observability. Capture and external export default off. Official Obsidian skills are included at a pinned revision with MIT attribution. Evolution selects simple Pi fixes before expensive ShinkaEvolve experiments and may use LangSmith Engine diagnostics only when explicitly configured. See [memory and review](docs/MEMORY_AND_EVOLUTION.md).
