---
type: guide
title: Repository Quickstart
description: Orients researchers to the DeepWiki API, reusable evaluation bench, and repository guard tooling, with links to the relevant architecture and workflow guides.
tags: [quickstart, navigation, research]
verified:
  - by: openwiki/0.9.0
    at: 2026-11-30T02:38:51.337Z
sources:
  - id: openwiki-source-3735ab176e28991527cac53d
    resource: repo://api/pyproject.toml
  - id: openwiki-source-5fede8072dc5e1997edd8ad3
    resource: repo://api/README.md
  - id: openwiki-source-0e4873fe2b307e6d174b3fed
    resource: repo://bench/pyproject.toml
  - id: openwiki-source-23775c3de52f3ab95a13cb8b
    resource: repo://README.md
generated: { by: "omp", at: "2026-11-30T02:38:51.337Z" }
---

# Repository Quickstart

`deepwiki-open` is an experimental research repository for code-aware repository intelligence, SWE-agent reliability, and reproducible research infrastructure. It combines the application API with a separately packaged benchmark system and repository-level documentation/agent-context guards. It is not a finished product specification; use experiments to test ideas and deterministic checks when an invariant is ready to be enforced.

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
