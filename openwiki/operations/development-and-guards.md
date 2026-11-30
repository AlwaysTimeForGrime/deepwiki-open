---
type: operations
title: Development and Repository Guards
description: Provides repository development and test entrypoints and explains deterministic CI and pre-commit checks for generated documentation and agent context.
tags: [operations, testing, documentation-hygiene, ci]
verified:
  - by: openwiki/0.9.0
    at: 2026-11-30T02:38:51.337Z
sources:
  - id: openwiki-source-dc5a77ea87637470e8b09c6f
    resource: repo://.github/workflows/docs-hygiene.yml
  - id: openwiki-source-4d1645cb6317345817452838
    resource: repo://.pre-commit-config.yaml
  - id: openwiki-source-3735ab176e28991527cac53d
    resource: repo://api/pyproject.toml
  - id: openwiki-source-5fede8072dc5e1997edd8ad3
    resource: repo://api/README.md
  - id: openwiki-source-a090569a3ae095d93b504c48
    resource: repo://scripts/check_agents_md_size.py
  - id: openwiki-source-347c8c7bad28f4b4d07a7587
    resource: repo://scripts/check_generated_docs.py
generated: { by: "omp", at: "2026-11-30T02:38:51.337Z" }
---

# Development and Repository Guards

This repository has separate Python projects for the API (`api/`) and reusable evaluation bench (`bench/`), plus repository-level scripts and documentation workflows. Install and run each project in its own environment. The repository README frames the work as experimental research: hypotheses and measurements should be reproducible, while deterministic guards are used for mechanically enforceable rules.

## Development and tests

For the API, use Python 3.13 or 3.14 and sync its project from the repository root with `uv sync --project api`. Start the service with `uv run --project api python -m api.main`; `PORT` defaults to 8001. `api/pyproject.toml` declares pytest, pytest-asyncio, and httpx in the `dev` extra.

The bench is a separately installable project with a `deepwiki-bench` CLI and a `test` extra. Its contributor rules in `bench/AGENTS.md` require the existing `uv` workflow and relevant focused tests after bench changes. The root `tests/README.md` describes API test categories and a runner (`python tests/run_tests.py`, with `--unit`, `--integration`, or `--api` filters); it notes that some integration tests require provider credentials or external services. Check that guidance against the actual test under work before relying on an individual invocation.

## Deterministic documentation guards

`check_agents_md_size.py` uses Git's tracked-file listing and standard-library Python to enforce three context budgets: root `AGENTS.md`, each non-root file, and the cumulative root-to-leaf chain. It normalizes line endings before counting, avoiding cross-platform count drift.

`check_generated_docs.py` invokes generated-doc check modes rather than rewriting outputs. It always checks the generated `llms.txt` surfaces; when it finds a Python interpreter that can import the bench CLI and the results module exists, it also runs `deepwiki-bench results index --check`. In strict mode or CI, absence of a usable bench interpreter is an error; outside strict mode it reports that the results check was skipped.

The docs-hygiene GitHub Actions workflow runs on pushes and pull requests targeting `main`. It installs the bench test extra, checks AGENTS limits, checks generated docs with `--strict`, and runs `bench/tests/test_docs_hygiene.py`. Pre-commit wires the same AGENTS and generated-doc checkers as always-run local hooks; other hooks cover whitespace, conflict markers, file types, private keys, large files, and Python lint/format. These local checks complement, but do not replace, focused project tests.

## Research and documentation conventions

Prefer falsifiable experiments and concrete, repeatable evidence over self-reported success. Benchmark changes that affect comparability, determinism, or metric semantics should be isolated and recorded. Documentation generation is checked against its source rather than hand-edited generated output. See [Evaluation System Architecture](../bench/evaluation-system.md), [Benchmark Experiment Workflows](../bench/experiment-workflows.md), and [Repository Intelligence Architecture](../architecture/repository-intelligence.md) for the systems these operations support.
