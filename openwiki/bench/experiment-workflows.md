---
type: workflow
title: Benchmark Experiment Workflows
description: Follows corpus discovery, retrieval and generation runs, and recipe workflows from CLI inputs to durable evaluation outputs.
tags: [benchmark, experiment, retrieval, generation]
verified:
  - by: openwiki/0.9.0
    at: 2026-12-05T15:38:45.362Z
sources:
  - id: openwiki-source-680be363cb4d2dc03635b07f
    resource: repo://bench/deepwiki_bench_cli/cli_recipe.py
  - id: openwiki-source-655b0b1c7b0ec2a6632d3584
    resource: repo://bench/deepwiki_bench/corpus.py
  - id: openwiki-source-98c32a11fd675331976c7d01
    resource: repo://bench/deepwiki_bench/runners/generate.py
  - id: openwiki-source-10a8d2d1dd81469ab803cde0
    resource: repo://bench/deepwiki_bench/runners/retrieval.py
generated: { by: "omp", at: "2026-12-05T15:38:45.362Z" }
---

# Benchmark Experiment Workflows

A benchmark is built as a sequence of reproducible inputs and run artifacts. The CLI resolves shared settings, commands prepare corpus/questions, runners execute a single evaluation, and configured recipes compose multiple child runs. The [Evaluation System Architecture](evaluation-system.md) explains the node model; [Benchmark Results and Provenance](results-and-provenance.md) covers artifact lineage and publication.

## Prepare a corpus

The `scan` and `chunks` commands in `deepwiki_bench_cli` expose file discovery and chunk construction. Discovery filters source suffixes and configured exclusions, orders files deterministically, and supports stride and maximum-file bounds. Common generated/build directories are excluded by default. `SourceLoader` resolves each path under the repository root, reads text, and records repository-relative identity, language, and line count. A selected chunker then turns source files into chunks, which are the retrieval corpus and later context units.

## Run retrieval

`RetrievalRunner.prepare` requires a question file, scans source, rejects empty source sets, builds chunks, and loads the question dataset; empty chunks or queries are errors. It groups chunk indices by file and records the query-set digest. The runner then creates a run directory and initial manifest, embeds document chunks and query texts through the selected provider, checks vector counts, ranks chunks for each query, and computes retrieval metrics plus bootstrap intervals. It writes ranked results and related artifacts and updates the manifest with status, metrics, baseline comparison, usage, and artifact references. Exceptions leave a failed manifest; keyboard interruption records a cancelled run.

Use the dedicated retrieval command to run or inspect this stage directly. Provider choice, embedding model, file extensions, chunker, query file, top-k values, and output directory are controlled by command options and benchmark configuration. `--repo`, `--runs-dir`, `--format`, and environment-backed common settings are resolved by the root CLI.

## Run generation from retrieval context

`GenerateRunner` consumes a retrieval run directory, reading its manifest, query records, and ranked results. For selected queries it takes ranked chunks in order up to the context character budget, builds a deterministic prompt, calls the supplied generator, and evaluates the answer against expected citations and symbols. It writes per-query answers, aggregate metrics, confidence intervals, usage, and artifacts into a child run directory. A generation failure updates the child manifest to `failed` before re-raising.

## Compose and control a recipe

`deepwiki-bench run <recipe> --plan` compiles the configured recipe, builds a `RunContext`, and produces a cost/request plan without executing the workflow. The recipe command checks unpriced nodes and the estimated upper-cost ceiling before live execution; actual runs require the configured confirmation path. `--dry-run` aliases `--plan`, `--set KEY=VALUE` applies recipe overrides, and `--allow-unpriced` permits execution when some provider prices are unknown. The CLI accepts a recipe name, or `run --list` lists configured recipes.

Recipes can compile into the validated workflow graph: each node is a typed stage, and downstream stages consume parent run outputs. The workflow runtime records a top-level run and node-level child runs, so rerank, purity, generation, and decision steps preserve their own output and metrics while remaining connected to the originating evaluation.

## Reliability and boundaries

Corpus and query validation fail early when the experiment lacks source, chunks, questions, or a required provider/model. Live-provider setup can fail for missing credentials; the recipe command maps that to a missing-key error. Retrieval checks provider vector counts before ranking, and runner failures preserve status/error metadata rather than appearing as successful evaluations. Keep evaluation settings and fixtures comparable: benchmark-specific guidance is in `bench/AGENTS.md`.
