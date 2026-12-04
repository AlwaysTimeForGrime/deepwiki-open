---
type: guide
title: Repository Quickstart
description: Orients researchers to the DeepWiki API, reusable evaluation bench, and repository guard tooling, with links to the relevant architecture and workflow guides.
tags: [quickstart, navigation, research]
verified:
  - by: openwiki/0.9.0
    at: 2026-12-04T19:16:07.938Z
sources:
  - id: openwiki-source-6d4b4e707b8d60b6ccfa3425
    resource: repo://.github/workflows/openwiki-update.yml
  - id: openwiki-source-3735ab176e28991527cac53d
    resource: repo://api/pyproject.toml
  - id: openwiki-source-5fede8072dc5e1997edd8ad3
    resource: repo://api/README.md
  - id: openwiki-source-965274a870615da26b0de779
    resource: repo://api/routers/wiki.py
  - id: openwiki-source-a34c71bdf7a2fddbac30f06f
    resource: repo://azure-openwiki.yml
  - id: openwiki-source-0e4873fe2b307e6d174b3fed
    resource: repo://bench/pyproject.toml
  - id: openwiki-source-d946d2db0e3011f41cb02487
    resource: repo://docs/openwiki-workflow.myst.md
  - id: openwiki-source-112653815ecb1506042bafa1
    resource: repo://myst.yml
  - id: openwiki-source-23775c3de52f3ab95a13cb8b
    resource: repo://README.md
  - id: openwiki-source-ad4f0c94121857bb5458bd25
    resource: repo://scripts/generate_llms_txt.py
  - id: openwiki-source-1e046b2675b52d9e13976e40
    resource: repo://scripts/openwiki_ado_pr.ps1
generated: { by: "omp", at: "2026-12-04T19:16:07.938Z" }
---

# Repository Quickstart

`deepwiki-open` is an experimental research repository for code-aware repository intelligence, SWE-agent reliability, and reproducible research infrastructure. It combines the application API with a separately packaged benchmark system and repository-level documentation/agent-context guards. It is not a finished product specification; use experiments to test ideas and deterministic checks when an invariant is ready to be enforced.

This OpenWiki corpus is a generated, claim-backed code-navigation adjunct; it complements authored docs and is excluded from the MyST site and LLM corpus. The application's `/wiki/tasks` feature generates a separate user-facing wiki; see [Chat and Wiki Generation Workflows](workflows/chat-and-wiki-generation.md). For repository wiki regeneration and ADO PR review, see the [OpenWiki workflow](../docs/openwiki-workflow.myst.md); the `azure-openwiki.yml` pipeline runs daily at 08:00 UTC and can also be queued manually.

## Choose your path

- **Understand the API and indexing pipeline:** start with [Repository Intelligence Architecture](architecture/repository-intelligence.md).
- **Trace a chat or wiki request:** read [Chat and Wiki Generation Workflows](workflows/chat-and-wiki-generation.md).
- **Configure model providers or embeddings:** see [Model Provider Integrations](integrations/model-providers.md).
- **Understand bench stages and workflow graphs:** read [Evaluation System Architecture](bench/evaluation-system.md).
- **Run a corpus/retrieval/generation experiment:** follow [Benchmark Experiment Workflows](bench/experiment-workflows.md).
- **Trace results and provenance:** see [Benchmark Results and Provenance](bench/results-and-provenance.md).
- **Run tests or documentation/CI guards:** start with [Development and Repository Guards](operations/development-and-guards.md).

## Working locally

The API is installed and launched as its own project from the repository root:

```bash
uv sync --project api
uv run --project api python -m api.main
```

The service listens on port `8001` by default (`PORT` overrides it). Provider credentials are needed only for providers and embedding modes you use; see `api/README.md` for environment setup. The evaluation bench is another standalone project with its `deepwiki-bench` console command declared by `bench/pyproject.toml`; install it with `uv sync --project bench`, then inspect `deepwiki-bench --help` and use [the experiment workflow guide](bench/experiment-workflows.md) for safe planning and execution.

## Research and verification

Prefer falsifiable hypotheses, controlled comparisons, and preserved provenance. Avoid changing benchmark meaning to improve results. The benchmark package has local guidance in `bench/AGENTS.md`; repository test categories and commands are described in `tests/README.md`. Documentation-hygiene CI checks generated docs and context budgets; see [Development and Repository Guards](operations/development-and-guards.md).
