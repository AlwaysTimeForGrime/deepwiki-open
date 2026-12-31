# Documentation router

Read the guidance or plan relevant to your task:

## Active documentation

### Workflow

- [Agent workflow](workflow/agent-workflow.myst.md) — safe agent workflow for code and documentation changes.
- [Human workflow](workflow/human-workflow.myst.md) — workstation-to-pull-request workflow.
- [Git tooling](workflow/git-tooling.myst.md) — assessed Git Extras commands, Toolbelt availability, and safe use.

### Azure DevOps

- [CMMI work item templates](azure-devops/cmmi-work-item-templates.myst.md) — canonical field payloads, naming, and state rules for the CMMI project.
- [Azure DevOps MCP integration](azure-devops/azure-devops-mcp.myst.md) — on-premises ADO MCP server, credential boundary, PR workflow.
- [Azure DevOps MCP upgrade runbook](azure-devops/azure-devops-mcp-upgrade.myst.md) — replay the on-premises delta onto a new Microsoft release without moving published tags.
- [Azure DevOps MCP capability matrix](azure-devops/azure-devops-mcp-matrix.myst.md) — per-tool access and verification status for the full on-premises MCP server.

### Security

- [Security scanning](security/security-scanning.myst.md) — Betterleaks, Syft, Grype, Trivy, and OSV-Scanner locally and on demand.
- [Commit-keyed CodeQL on the GitHub mirror](security/codeql-commit-scan.myst.md) — run CodeQL on a mirrored commit and cache the SARIF findings locally.

### Research

- [Agentic engineering loop](research/agentic-engineering-loop.myst.md) — the iterative evidence process the repository treats agentic engineering as.
- [Agentic-loop pilot baseline](research/agentic-loop-baseline.myst.md) — first end-to-end ADO pilot observation.
- [Graph pipeline](research/graph-pipeline.myst.md) — the in-repo code graph: what the writers do, why the order is load-bearing, what was measured and rejected, and what is next.
- [Python SCIP toolchain recommendation](research/python-scip-toolchain.myst.md) — Pyrefly as the SCIP producer.
- [Documentation compiler spike plan](research/documentation-compiler-spike-plan.myst.md) — evaluate compiler-backed doc tooling; excludes `scratchpad/`.
- [Guardian model next steps](research/guardian-model-next-steps.myst.md) — observed 5k/50k SFT evidence (96% at 223 MiB after 32k vocabulary pruning), size/latency vs. accuracy levers, training speedups, and the two-stage specialization roadmap.

### Tooling

- [Moonrepo integration](tooling/moon-integration.myst.md) — moon as task runner and monorepo manager.

### Reference

- [Documentation links](reference/links.myst.md) — curated external references plus the unvetted candidate inbox.

## Active plans

None currently active.

## Decisions

- [ADR/AGENTS.md](ADR/AGENTS.md) — architectural and research decision records.

## Generated documentation

- [docs/index.myst.md](index.myst.md) — generated documentation site map (compiled by `scripts/generate_llms_txt.py`; `llms.txt` and `llms-full.txt` are retired from Git commits).
