---
type: architecture
title: Evaluation System Architecture
description: Explains the reusable benchmark package, its composable evaluation workflows, planning and execution lifecycle, and command-line boundary.
tags: [benchmark, evaluation, workflow, architecture]
verified:
  - by: openwiki/0.9.0
    at: 2026-11-30T02:38:51.337Z
sources:
  - id: openwiki-source-66d5aa5d532bb8d33edde9c0
    resource: repo://bench/deepwiki_bench_cli/cli.py
  - id: openwiki-source-4d3846ecf42ba87bbce59632
    resource: repo://bench/deepwiki_bench/workflow_execution.py
  - id: openwiki-source-5e98695f45b03360c1c158fe
    resource: repo://bench/deepwiki_bench/workflow_graph.py
  - id: openwiki-source-961032f78240af98500f9ec0
    resource: repo://bench/deepwiki_bench/workflow.py
  - id: openwiki-source-0e4873fe2b307e6d174b3fed
    resource: repo://bench/pyproject.toml
generated: { by: "omp", at: "2026-11-30T02:38:51.337Z" }
---

# Evaluation System Architecture

`bench/` is a standalone Python package (`deepwiki-bench`) for repeatable evaluation of codebase-intelligence methods. The package separates evaluation primitives and runners from the CLI package. It supports task-specific retrieval, reranking, generation, decision, and purity work; composable workflows coordinate those stages, while run/result storage and reports preserve evidence for later comparison. The API implementation is a separate Python project under `api/`.

## Package and command boundaries

The `deepwiki-bench` console command enters `deepwiki_bench_cli.cli:main`. Its Click command tree delegates command groups to focused modules for corpus preparation, environment, evaluation, inspection, postprocessing, questions, retrieval, reports, run management, and results. The CLI builds shared settings from TOML configuration, profiles, environment variables, and explicit options; command modules then call benchmark library APIs.

The library exposes reusable data and evaluation code under `bench/deepwiki_bench/`. `runners/` implement evaluation operations; `evaluators/` compute result dimensions such as retrieval, generation, purity, and relationships. `providers/` isolate live and cache-only external transports. This separation lets the same evaluation code be driven by the CLI or composed into workflows.

## Composable workflow model

A `BenchWorkflow` is a named collection of serializable, typed stage nodes and optional explicit edges. When edges are omitted, neighboring nodes form a parent chain. Validation rejects empty workflows, duplicate IDs, dangling or self edges, duplicate input slots, missing required inputs, cycles, and ranked-input incompatibilities. Nodes declare capabilities and required slots, and own their planning and execution logic; the graph is responsible for deterministic topology, input wiring, and graph identity.

Planning runs nodes in topological order, supplying each node with plans from its upstream slots. Node plans estimate requests, tokens, and costs, recording when pricing is unavailable; the workflow plan aggregates estimates and binds them to graph, code, and input provenance. Retrieval nodes prepare chunks and queries and invoke a retrieval runner; downstream rerank, purity, generation, and decision nodes consume parent run artifacts through their task-specific runners.

Execution first verifies that the supplied plan matches the workflow graph and resolves required providers before creating a run directory. It writes a running manifest, executes nodes in topological order, records metrics and usage, then writes a succeeded manifest. On failure it records the failed node and accumulated usage, persists a failed manifest, and raises `WorkflowRunError` identifying the node. Workflow definitions are therefore declarative, while each node remains the owner of its domain-specific work.

## Experiment surface and navigation

Use [Benchmark Experiment Workflows](experiment-workflows.md) for how CLI inputs become corpus, retrieval, and generation runs. Use [Benchmark Results and Provenance](results-and-provenance.md) for lineage, result persistence, and publication. Repository-wide development and guard commands are collected in [Development and Repository Guards](../operations/development-and-guards.md).
