---
type: operations
title: Development and Repository Guards
description: Provides repository development and test entrypoints and explains deterministic CI and pre-commit checks for generated documentation and agent context.
tags: [operations, testing, documentation-hygiene, ci]
verified:
  - by: openwiki/0.9.0
    at: 2026-12-04T19:16:07.938Z
sources:
  - id: openwiki-source-dc5a77ea87637470e8b09c6f
    resource: repo://.github/workflows/docs-hygiene.yml
  - id: openwiki-source-6d4b4e707b8d60b6ccfa3425
    resource: repo://.github/workflows/openwiki-update.yml
  - id: openwiki-source-4d1645cb6317345817452838
    resource: repo://.pre-commit-config.yaml
  - id: openwiki-source-3735ab176e28991527cac53d
    resource: repo://api/pyproject.toml
  - id: openwiki-source-5fede8072dc5e1997edd8ad3
    resource: repo://api/README.md
  - id: openwiki-source-a34c71bdf7a2fddbac30f06f
    resource: repo://azure-openwiki.yml
  - id: openwiki-source-1f98a15b17672601d63fde98
    resource: repo://docs/moon.yml
  - id: openwiki-source-d946d2db0e3011f41cb02487
    resource: repo://docs/openwiki-workflow.myst.md
  - id: openwiki-source-ba0f683052f0828216e448d4
    resource: repo://moon.yml
  - id: openwiki-source-112653815ecb1506042bafa1
    resource: repo://myst.yml
  - id: openwiki-source-23775c3de52f3ab95a13cb8b
    resource: repo://README.md
  - id: openwiki-source-a090569a3ae095d93b504c48
    resource: repo://scripts/check_agents_md_size.py
  - id: openwiki-source-347c8c7bad28f4b4d07a7587
    resource: repo://scripts/check_generated_docs.py
  - id: openwiki-source-ad4f0c94121857bb5458bd25
    resource: repo://scripts/generate_llms_txt.py
  - id: openwiki-source-1e046b2675b52d9e13976e40
    resource: repo://scripts/openwiki_ado_pr.ps1
generated: { by: "omp", at: "2026-12-04T19:16:07.938Z" }
---

# Development and Repository Guards

This repository has separate Python projects for the API (`api/`) and reusable evaluation bench (`bench/`), plus repository-level scripts and documentation workflows. Install and run each project in its own environment. The repository README frames the work as experimental research: hypotheses and measurements should be reproducible, while deterministic guards are used for mechanically enforceable rules.

## Development and tests

For the API, use Python 3.13 or 3.14 and sync its project from the repository root with `uv sync --project api`. Start the service with `uv run --project api python -m api.main`; `PORT` defaults to 8001. `api/pyproject.toml` declares pytest, pytest-asyncio, and httpx in the `dev` extra.

The bench is a separately installable project with a `deepwiki-bench` CLI and a `test` extra. Its contributor rules in `bench/AGENTS.md` require the existing `uv` workflow and relevant focused tests after bench changes. The root `tests/README.md` describes API test categories and a runner (`python tests/run_tests.py`, with `--unit`, `--integration`, or `--api` filters); it notes that some integration tests require provider credentials or external services. Check that guidance against the actual test under work before relying on an individual invocation.

## Deterministic documentation guards

`check_agents_md_size.py` uses Git's tracked-file listing and standard-library Python to enforce three context budgets: root `AGENTS.md`, each non-root file, and the cumulative root-to-leaf chain. It normalizes line endings before counting, avoiding cross-platform count drift.

`check_generated_docs.py` always runs `scripts/generate_llms_txt.py --check`. It adds the bench results-index check only when a usable Python interpreter can import the bench CLI and `bench/deepwiki_bench/results.py` exists. If no usable interpreter is found, strict mode or CI fails; non-strict local mode reports that the results-index check was skipped.

The GitHub docs-hygiene workflow runs on pushes and pull requests targeting `main`; it installs the locked bench test extra and runs `moon run root:docs`. The root task runs the AGENTS size checker, generated-doc freshness checks, strict MyST build/link validation, and `bench/tests/test_docs_hygiene.py`. Azure Pipelines invokes the same Moon task; local pre-commit hooks also run the AGENTS, generated-doc, and MyST checks as always-run hooks. These repository contracts complement focused project tests.

## OpenWiki adjunct

The repository keeps `openwiki/` as a generated, claim-backed code-navigation wiki, separate from authored documentation and the API's runtime `/wiki/tasks` flow. It is excluded from the MyST site and LLM corpus; the [OpenWiki workflow](../../docs/openwiki-workflow.myst.md) covers its lifecycle.

`azure-openwiki.yml` is the canonical daily/manual updater. It runs from `main`, generates with pinned OpenWiki dependencies, and creates or updates an ADO PR on `openwiki/update`; it never auto-merges. The ADO setup still requires pipeline registration, protected model credentials, Build Service permissions, and a Windows agent that trusts and can reach the HTTPS collection. The GitHub workflow retains only manual dispatch as a legacy trigger, creates GitHub PRs, and excludes itself from staging so it cannot restore the schedule.

## Research and documentation conventions

Prefer falsifiable experiments and concrete, repeatable evidence over self-reported success. Benchmark changes that affect comparability, determinism, or metric semantics should be isolated and recorded. Documentation generation is checked against its source rather than hand-edited generated output. See [Evaluation System Architecture](../bench/evaluation-system.md), [Benchmark Experiment Workflows](../bench/experiment-workflows.md), and [Repository Intelligence Architecture](../architecture/repository-intelligence.md) for the systems these operations support.
