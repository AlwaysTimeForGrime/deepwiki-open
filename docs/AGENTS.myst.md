---
title: "Documentation router"
description: "Read the guidance or plan relevant to your task:"
keywords:
  - "documentation"
  - "router"
---

```{note} Router source
The adjacent `AGENTS.md` remains the canonical plain-Markdown router; this file is its MyST companion.
```
(docs-router)=
# Documentation router

Read the guidance or plan relevant to your task:

## Active documentation

- [Agent workflow](agent-workflow.myst.md) — safe agent workflow for code and documentation changes.
- [Human workflow](human-workflow.myst.md) — workstation-to-pull-request workflow.
- [Git tooling](git-tooling.myst.md) — assessed Git Extras commands, Toolbelt availability, and safe use.
- [Security scanning](security-scanning.myst.md) — Betterleaks, Syft, Grype, Trivy, and OSV-Scanner locally and on demand.
- [Azure DevOps MCP integration](azure-devops-mcp.myst.md) — on-premises ADO MCP server, credential boundary, PR workflow.
- [Azure DevOps MCP upgrade runbook](azure-devops-mcp-upgrade.myst.md) — replay the on-premises delta onto a new Microsoft release without moving published tags.
- [Azure DevOps MCP capability matrix](azure-devops-mcp-matrix.myst.md) — per-tool access and verification status for the full on-premises MCP server.
- [OpenWiki workflow](openwiki-workflow.myst.md) — regenerate the optional OpenWiki code wiki.
- [Commit-keyed CodeQL on the GitHub mirror](codeql-commit-scan.myst.md) — run CodeQL on a mirrored commit and cache the SARIF findings locally.
- [Python SCIP toolchain recommendation](python-scip-toolchain.myst.md) — Pyrefly as the SCIP producer.
- [Graph pipeline](graph-pipeline.myst.md) — the in-repo code graph: what the writers do, why the order is load-bearing, what was measured and rejected, and what is next.
- [Documentation links](links.myst.md) — curated external references.
- [Documentation compiler spike plan](documentation-compiler-spike-plan.myst.md) — evaluate compiler-backed doc tooling; excludes `archive/` and `scratchpad/`.

## Active plans

None currently active; see archive for historical plans.

## Decisions

- [ADR/AGENTS.md](ADR/AGENTS.md) — architectural and research decision records.

## Generated documentation

- [docs/llms.txt](llms.txt) — generated short documentation index.
- [docs/llms-full.txt](llms-full.txt) — generated full documentation corpus.

## Archive (historical, not policy)

- [archive/AGENTS.md](archive/AGENTS.md) — historical plans, handoffs, and research; preserve archival material.
