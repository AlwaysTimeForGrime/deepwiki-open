---
title: "Guardian MLflow local-first server integration and platform contract"
description: "Adopt local-first MLflow as Guardian's unified tracking, tracing, evaluation, prompt-registry, and model-lineage platform behind hexagonal ports/adapters, with canonical Guardian evaluation and fail-open behavior."
date: 2026-12-30
keywords:
  - guardian
  - mlflow
  - tracing
  - observability
  - evaluation
  - prompt-registry
  - model-registry
  - server-integration
  - hexagonal
  - ports-and-adapters
label: adr-0017
---

# Guardian MLflow local-first server integration and platform contract

- **Status:** Accepted
- **Decision owner:** Guardian (`training/`)
- **Consulted:** Project Owner (Sol)
- **Supersedes:** none
- **Related:** [Guardian README](../../training/README.md), [Guardian FUTURE](../../training/FUTURE.md), [Guardian SageMaker training design](../superpowers/specs/2026-12-18-guardian-sagemaker-train-design.md), [Guardian AutoRound quantization ADR](0016-guardian-autoround-gguf-quantization.myst.md), [Reflex analyzer port ADR](0012-reflex-analyzer-port-and-boundary.myst.md), [Reflex evaluation port ADR](0013-reflex-evaluation-port-and-boundary.myst.md), [Reflex design](../../reflex/DESIGN.md)

## Context and Problem Statement

Guardian currently uses MLflow as a thin, flat evaluation-run sink. The
implementation lives in `training/src/cerberus_training/mlflow_eval.py` and is called
once after an evaluation completes:

- `log_evaluation_run` creates one run in the `guardian-eval` experiment, named
  after the output directory; it logs a fixed subset of evaluation CLI args as
  params, aggregate summary metrics and latency min/p50/mean/max, two tags
  (`guardian.run_type=evaluation`, `guardian.output_dir`), and the
  `summary.json` / `rows.jsonl` artifacts. It marks the run `FINISHED` or
  `FAILED` and re-raises logging failures; the fail-open catch/warn lives in
  the caller (`eval.py`), which preserves local outputs. `discover_mlflow_runs`
  likewise raises and the dashboard catches it.
- The evaluation harness itself (`training/src/cerberus_training/eval.py`,
  `training/src/cerberus_training/metrics.py`) remains Guardian-owned: strict JSON
  output (`reason` + `decision`), per-row records, slices, and local
  `summary.json`/`rows.jsonl` artifacts. `discover_mlflow_runs` and the
  FastAPI dashboard (`training/src/cerberus_training/dashboard.py`) only read a small
  summary table of those runs.
- The default tracking store is MLflow 3.18's working-directory SQLite store
  (`sqlite:///.../mlflow.db`) with a local file artifact root (`mlruns/<id>`).
  When the owner points an `mlflow` CLI server at that SQLite file and opens
  the UI, the GenAI experiment Overview shows the onboarding empty state
  (“Send your first trace to MLflow”), the sidebar exposes `Traces`, `Issues`,
  `Dashboard`, `Sessions`, `Judges`, `Review`, `Datasets`, `Evaluation runs`,
  `Playground`, `Prompts`, `Agent versions`, and `AI Gateway`, Model-training
  mode adds `Model registry`, and AI Registry exposes empty `Prompts`, `MCP`,
  and `Skills` surfaces. The only populated surface is a list of five
  evaluation runs holding aggregate percentages.
- Training (`guardian-eval train`, both custom SageMaker `ModelTrainer` and
  managed `SFTTrainer`) writes nothing to MLflow. Training settings, dataset
  digest, SageMaker job identity, and the new `runs/<job-name>` Hugging Face
  upload branch live only in previews, S3/CloudWatch, and Hugging Face. An
  evaluation cannot be traced back to the training run, dataset, prompt
  version, or model artifact/revision it evaluated.
- Guardian has no port/adapter boundary for experiment tracking analogous to
  Reflex's `ports/` / `adapters/` split (`reflex/reflex/ports`,
  `reflex/reflex/adapters`). MLflow concepts and `MlflowClient` calls live
  directly in `mlflow_eval.py`; eval, dashboard, and tests depend on that
  module, while CLI/settings only forward MLflow options. MLflow is only listed
  in Guardian's `dev`/`gpu` dependency groups and is imported lazily, so a
  base install can silently fall back to warning-only behavior.

Presentation/UI integration is deferred to a separate architecture decision;
this record covers the Guardian/MLflow server integration and platform
contract only.

The owner's broader concern is that MLflow is a single lightweight local
platform that can run on a laptop, but Guardian is using only a small fraction
of it. The unused surfaces relevant to Guardian are not cosmetic: tracing
would make per-row model requests/outputs, decisions, errors, and latency
inspectable; GenAI evaluation datasets/scorers/judges would make evaluation
result inspection and regression analysis richer; prompt versioning and model
registry/lineage would connect prompts, checkpoints, GGUF quantizations,
evaluations, and deployment aliases; CI-quality trace/eval history would let
MLflow's own UI and assistant answer questions that currently require manual
scripting. The alternative ecosystem direction (a Langfuse/LiteLLM-style
multi-service observability stack) is rejected as far too heavy for the local
laptop-first constraint — the observed alternative involves multiple VMs and
external services.

The question is how to make MLflow Guardian's local-first experimentation,
tracing, evaluation, prompt-registry, and model-lineage platform without:

- making MLflow's Python SDK leak into every Guardian module;
- requiring a remote server, hosted service, or heavy multi-service stack;
- duplicating model weights or raw datasets into the MLflow store;
- replacing Guardian's strict JSON evaluation harness or promotion metrics with
  a different scorer contract;
- breaking fail-open behavior, deterministic local artifacts, or offline
  tests; or
- introducing brittle presentation coupling into the core Guardian runtime.

## Decision Drivers

- **Local-first resource envelope:** the default platform must run as one
  lightweight Python process over a local SQLite tracking store with
  file-based artifacts on the owner's laptop; remote HTTP(S) tracking may be
  supported but must not be required. No heavy external observability stack
  (Langfuse/LiteLLM-style multiple services/VMs), and no mandatory
  Postgres/object-store dependency for local use. A `file:`/FileStore tracking
  URI is not used for Phase 1 prompt/model-registry/tracing features because
  MLflow's FileStore does not support prompt/model-registry linking; FileStore
  fallback, if kept, is limited to basic run logging.
- **Use MLflow as a platform, not a metrics table:** evaluation runs, per-row
  traces, evaluation datasets/expectations/scorers, prompt versions, model
  versions, training runs, and lineage should all be representable in the same
  local MLflow store and visible in its UI where Guardian has meaningful data.
- **Hexagonal / clean-code boundary:** Guardian's domain and application use
  cases should depend on Guardian-owned ports, not on MLflow types. MLflow is
  an adapter at the edge. This mirrors the Reflex `ports/` / `adapters/`
  separation and keeps offline tests and alternate implementations possible.
- **Use patterns only where they earn their place:** Ports & Adapters
  (Hexagonal), Adapter, Facade, and Null Object are justified by the MLflow
  boundary and fail-open behavior. A generic Strategy/Registry/EventBus
  framework, Observer event system, or plugin architecture is not justified
  until a second backend or real-time consumer exists.
- **Canonical evaluation contract remains deterministic:** Guardian's strict
  JSON schema, metrics, slices, and local `summary.json`/`rows.jsonl` remain
  the canonical promotion evidence unless a separate decision changes the
  gate. MLflow traces/evaluation surfaces mirror and extend visibility; they
  do not silently replace the metric definition.
- **Artifact efficiency:** MLflow holds run metadata, metrics, traces, small
  artifacts, prompt templates, and references. Model weights remain in Hugging
  Face/S3/local storage; datasets remain in the dataset source; MLflow stores
  identifiers, revisions/commits, SHA-256 digests, sizes, and sample metadata.
- **Trace volume must respect laptop resources:** emitted traces are bounded
  and configurable, default to the evaluation rows/samples where diagnostics
  matter, and never scale with the full training corpus. Retention and local
  store growth are documented operational concerns.
- **Security and privacy:** HF/AWS tokens, tracking credentials, and secrets
  never enter MLflow params, tags, traces, or artifacts. Evaluations that may
  contain real secrets (live/local tool calls) require redaction or explicit
  opt-in capture; synthetic dataset evaluations can retain prompt/input content
  locally by default.
- **Backward compatibility and staged adoption:** existing `guardian-eval`
  CLI flags, `--no-mlflow`, local artifact layouts, MLflow experiment/run
  filters, and tests remain valid. New surfaces are additive and delivered in
  small, independently verifiable phases.
- **No hidden server lifecycle:** Guardian does not silently spawn or depend on
  an MLflow server process. The local server is an explicit companion process
  (documented command), while the default local SQLite tracking store still
  supports serverless CLI logging.

## Considered Options

- **Option 1: Local-first MLflow server platform behind Guardian hexagonal
  ports/adapters, with staged tracing/evaluation/prompt/model/training
  integration (Selected).**
  Keep MLflow as one local service; isolate it behind Python ports/adapters;
  populate its tracing/eval/prompt/model surfaces incrementally; preserve local
  canonical eval outputs and fail-open behavior.
- **Option 2: Status quo — flat evaluation-only run logging plus manual MLflow
  CLI UI.** Keep `mlflow_eval.py` as-is; no training runs, traces, prompts, or
  models.
- **Option 3: Adopt MLflow GenAI evaluation/tracing as the primary evaluation
  framework.** Replace or wrap Guardian's evaluation loop with
  `mlflow.genai.evaluate`, MLflow scorers/judges, and trace-based evaluation
  as the source of truth for promotion metrics.
- **Option 4: Pattern-first pluggable observability framework
  (Strategy/Registry/Observer/EventBus).** Introduce a generic tracker port with
  multiple backends, event hooks, and a plugin registry before a second backend
  exists.
- **Option 5: Heavier external observability stack
  (Langfuse/LiteLLM/OTel-collector-style multi-service deployment).** Use a
  separate observability platform with multiple services/VMs for tracing and
  evaluation.
- **Option 6: Require a hosted/remote MLflow server.** Make HTTP(S) tracking
  with a shared server the only supported backend.
- **Option 7: Local files only, no MLflow.** Keep the configured output
  directory (`guardian-results/` by default) JSON and the existing FastAPI
  dashboard; do not adopt MLflow's platform surfaces.

Pattern candidates considered from the design-pattern cheat sheet:

- **Adapter (GoF):** maps Guardian domain concepts (run, trace, prompt version,
  model version) onto MLflow types and isolates incompatible interfaces.
  Selected inside the MLflow adapter.
- **Facade (GoF):** provides a small Guardian-owned application facade over the
  tracking/tracing/prompt/model ports so callers do not coordinate multiple
  adapters and fail-open logic. Selected as the application service layer.
- **Null Object pattern:** a no-op platform implementation for `--no-mlflow`,
  missing MLflow, and tests; selected for fail-open behavior.
- **Ports & Adapters / Hexagonal architecture:** dependency inversion between
  Guardian application/domain and MLflow; selected as the module boundary.
- **Strategy (GoF) / Registry pattern:** interchangeable tracker backends
  chosen at runtime; deferred because MLflow is the only planned backend and a
  second backend is speculative.
- **Observer (GoF):** live run/span event notifications; deferred because
  Guardian currently has batch evaluation/completion logging and no real-time
  event consumers.

## Decision Outcome

Chosen option: **Option 1 — Local-first MLflow server platform behind
Guardian hexagonal ports/adapters, with staged
tracing/evaluation/prompt/model/training integration**, because it directly
addresses the “1 of 99 facilities” gap while preserving local-first resource
limits, deterministic evaluation gates, fail-open behavior, and a clean
architectural boundary consistent with Reflex.

The decision is:

1. **MLflow 3.18.x is Guardian's local-first experimentation, tracing, and
   model-lineage platform.** One lightweight local `mlflow` server (or a direct
   local SQLite tracking store with file-based artifacts when no server is
   running) owns experiment runs, traces, evaluation datasets/assessments,
   prompt versions, model version references, training metadata, and lineage
   tags/params. The default local deployment is SQLite (`sqlite:///...mlflow.db`)
   plus file artifacts (`mlruns/<id>`), not a `file:`/FileStore tracking URI;
   HTTP(S) tracking remains an optional configuration. No multi-service
   observability stack is introduced.

2. **Guardian adopts a hexagonal tracking slice modeled on Reflex's
   `ports/` / `adapters/` separation.** The tracking slice consists of:
   - **Ports (Guardian-owned Protocols/interfaces and domain value objects)**
     grouped by role, not by MLflow API shape:
     - run/tracking port for run specs, params, metrics, tags, artifacts, and
       dataset references;
     - tracing port for emitting bounded per-row evaluation traces/spans and
       flushing/reading back trace identity;
     - prompt port for registering/resolving prompt versions and aliases and
       recording prompt digests;
     - model port for registering/querying model-version references, aliases,
       and lineage links;
     - evaluation-data port for datasets/expectations/evaluation records and
       optional scorer/judge results.
   - **Adapter(s) under `training/src/cerberus_training/adapters/mlflow/`** that
     implement the ports with the installed MLflow SDK (`MlflowClient`,
     top-level `mlflow.start_span` / `mlflow.update_current_trace` and
     `mlflow.tracing.fluent` helpers, `mlflow.genai`, `mlflow.data`,
     model-registry APIs). All `mlflow` imports outside the adapter are
     removed; the adapter handles lazy import, entity translation, redaction
     (reusing `training/diagnostics.py` `redact_value`/`redact_text` rather
     than duplicating rules), local/remote URI resolution, and error wrapping.
   - **Application facade/service (`GuardianTracking` or equivalent)** that
     coordinates ports for eval/train/dashboard use cases, applies fail-open
     policy, and owns the stable lineage key contract.
   - **Null/No-op implementation** for `--no-mlflow`, unavailable MLflow, and
     offline tests.
   - The design intentionally keeps the pattern surface small: Ports &
     Adapters + Adapter + Facade + Null Object; no generic Strategy/Registry
     plugin framework or Observer event bus yet.

3. **Keep Guardian's deterministic evaluation harness canonical; use MLflow's
   evaluation/tracing surfaces as the observation and diagnostics layer.**
   Guardian's strict JSON response contract, `metrics.py` definitions,
   `summary.json`, `rows.jsonl`, and local configured output directory
   (default `guardian-results/`) remain the source of truth for promotion
   gates. MLflow gains:
   - enriched evaluation runs with protocol provenance: git revision, prompt
     name/version/digest, model repo/revision/quantization/SHA-256/size,
     dataset id/split/sample/seed/revision or digest, full sampling/context/
     runtime settings, flattened slice metrics, and existing aggregate metrics;
   - **per-row evaluation traces** (bounded by configuration): a root trace/span
     for each evaluated row capturing row identity/slice metadata, expected
     label, predicted decision, validity/error, reason, and latency, with child
     spans for prompt assembly/tokenization (`/tokenize`) and model completion
     (`/v1/chat/completions` or equivalent) and relevant model/runtime
     attributes. Trace IDs are recorded in row metadata/artifacts where
     practical so local rows can be cross-referenced to the MLflow Traces view;
   - evaluation datasets/expectations and optional MLflow scorers/judges for
     diagnostics and regression review (for example strict JSON validity,
     expected-label match, slice-focused scorers), while canonical metrics and
     promotion decisions stay in Guardian's harness. Migrating the gate itself
     to `mlflow.genai.evaluate` would be a separate ADR;
   - issues/review/session/assistant workflows only where they consume these
     traces/evaluations; they are optional consumers, not prerequisites;
   - prerequisite data-model extensions: add explicit model repo/revision
     fields to eval settings/`EvalArgs` (instead of relying on `getattr` in
     `mlflow_eval.py`), and add optional `trace_id` plus separate tokenize vs
     completion latency fields to `EvalRecord`/`rows.jsonl` serialization in a
     backward-compatible way so traces link back to local rows;
   - **trace runtime and settings contract:** the adapter explicitly binds
     traces to the configured experiment (never relying on active/default
     experiment 0), manages trace/span context safely across AnyIO worker
     tasks (one root trace per row, no cross-worker context bleed), flushes
     with `mlflow.flush_trace_async_logging()` before process exit/readback,
     and verifies persisted traces through `mlflow.get_trace` /
     `mlflow.search_traces`. Configuration defaults: tracing enabled when
     MLflow is enabled (`--mlflow-trace/--no-mlflow-trace`), default cap
     `mlflow_trace_max_rows = 1000` traced rows per evaluation run (`0`
     disables; deterministic cap; training corpora are never traced), and
     capture mode (`mlflow_capture_io`, `--mlflow-capture-io/--no-mlflow-capture-io`)
     defaults to redacted input/output for synthetic validation datasets and
     metadata-only for live/local tool-call datasets. Because classic run
     metrics and dataset inputs alone do not guarantee population of MLflow's
     GenAI Evaluation/Datasets/Overview surfaces, Phase 1 includes a spike that
     attaches trace-level assessments (`mlflow.log_expectation` /
     `mlflow.log_feedback`) and/or diagnostic `mlflow.genai.evaluate` runs and
     records which mechanism populates those pages without changing the
     canonical gate.

4. **Register prompts and models as versioned platform entities without
   duplicating artifacts.**
   - The static system prompt
     (`training/src/cerberus_training/resources/context_prompt.txt`, loaded through
     `prompt.py`) is registered in MLflow Prompt Registry with
     an explicit name, versions, tags/commit messages, and optional aliases
     (aliases are set with a separate
     `mlflow.genai.set_prompt_alias(name, alias, version)` call; names must
     satisfy MLflow prompt-name rules).
     The repository file remains Git's source of truth; MLflow records the
     versioned runtime contract and digest. Evaluation and training runs record
     the prompt name/version/alias/SHA-256 they used. Prompt changes become
     visible in eval history and Playground; the repo loader remains able to
     run offline.
   - Model versions reference real artifacts by external identity: Hugging
     Face repo + branch/revision + commit, base model + revision, GGUF
     quantization/size/SHA-256, and/or S3/local path. MLflow Model Registry
     / logged-model metadata and aliases (for example candidate/champion) link
     models to evaluation runs and training runs. Model weights are not copied
     into the MLflow artifact store. A temp-SQLite integration test verifies
     that an external HF/S3 `source` reference can be registered with aliases
     without a local artifact copy; if MLflow requires a source artifact
     marker, the adapter records a small reference manifest instead of weights.
   - Datasets are referenced by id/split/rows/sha256 (and MLflow dataset input
     records where useful); raw training/evaluation rows are not duplicated as
     MLflow artifacts beyond the existing small `rows.jsonl` summary artifact.

5. **Log training runs from the local orchestrator, keeping SageMaker decoupled
   from MLflow by default.** Training and evaluation share the MLflow options
   (`--mlflow/--no-mlflow`, `--mlflow-tracking-uri`, `--mlflow-experiment` /
   `GUARDIAN_MLFLOW_*`); the default training experiment is the dedicated
   `guardian-train` experiment, while evaluation keeps `guardian-eval`.
   Cross-experiment lineage uses tags/params. Each confirmed, non-dry-run
   training submission creates one run per job identity in `guardian-train`
   (searching/updating an existing run with the same
   `guardian.sagemaker_job_name` rather than creating duplicates on retry or
   reconciliation). The run records preview
   metadata — backend, compute mode, instance/Spot settings, runtime limits,
   base model, dataset provenance, S3 locations, output repo/revision,
   hyperparameters, model-trainer tuning flags (`use_liger_kernel`,
   `gradient_checkpointing`, `gradient_accumulation_steps`, `save_steps`,
   `dataloader_num_workers`), and redacted warnings — plus SageMaker job
   identity and terminal status/timing as polling/outcome data arrives.
   `--dry-run`, cancelled confirmation, and pre-submit validation failures
   create no MLflow runs. The remote `training/remote/entrypoint.py` and its
   requirements stay free of MLflow by default; optional remote logging would
   be a separate decision with explicit remote tracking/credential handling.
   Lifecycle behavior:
   - With default `--wait`, `wait_for_job(..., on_poll=...)` updates the run
     tags/metrics as polls arrive and terminates it `FINISHED` on Completed,
     `FAILED` on Failed/termination error, and `KILLED`/FAILED on Stopped, with
     failure reason and billable/training seconds.
   - With `--no-wait`, or if the submitting process exits/crashes before
     polling completes, the run is left `RUNNING` with
     `guardian.training_status=submitted_unmonitored` and
     `guardian.sagemaker_job_name`; a later reconcile invocation (or next
     training submission finding that key) updates it. Local CPU override
     `GUARDIAN_TRAIN_CPU=true` is recorded as the effective runtime mode.
   Backend-aware lineage details:
   - **Dataset provenance and `--dataset-s3-uri`:** when a local export is
     used, record rows/approve/deny counts and SHA-256 from the prepared
     dataset. When `--dataset-s3-uri` reuses an S3 object, those fields are
     null; record `dataset_bytes` and `training_data_uri` (and an explicit
     dataset source/URI such as `guardian.dataset_source=s3` /
     `guardian.dataset_uri`) instead. Do **not** log the default `dataset`
     setting (`Janat96/guardian-dataset-english`) as authoritative while S3
     reuse is active; nullable/absent fields must be represented as missing,
     not fabricated.
   - **Output revision semantics:** `guardian.model_revision` records
     `plan.preview.output_revision` — resolved from explicit
     `--output-revision` or `runs/<plan.job_name>` — never derived from the
     timestamp-suffixed `submitted.job_name` that SageMaker returns. A
     matching model-revision option/lineage parameter must be added to the
     evaluation flow (and the printed post-training eval command must include
     the revision/branch, not just `--model-repo <repo>:<quant>`) before
     evaluation-to-training lineage is complete.
   - **Managed `SFTTrainer` backend:** record `compute_mode` (`serverless` /
     `serverful`), `training_type` (`lora` / `full`), `sequence_length`
     bucket, `model_package_group`, and, on completion,
     `output_model_package_arn` from `JobOutcome`. Do not assume Hugging Face
     `output_repo` / `output_revision` / `quant` fields exist for managed SFT.
   - **Status polling seam:** use `wait_for_job(..., on_poll=...)` in
     `training/monitor.py` to update the MLflow training run with job outcome
     data (status, billable/training seconds, failure reason, model package
     ARN) as polls complete; no parallel polling loop.

6. **Define a versioned lineage contract with explicit key kinds, entities,
   mutability, and backward-compatible legacy params.** Stable documented keys
   link training, models, prompts, datasets, evaluations, and traces:

   | Key | Kind | Entity | Mutability / notes |
   | --- | --- | --- | --- |
   | `guardian.run_type` | tag | training/evaluation run | `training` or `evaluation`; existing eval filter preserved |
   | `guardian.output_dir` | tag | evaluation run | legacy tag retained |
   | `guardian.git_commit`, `guardian.harness_version` | tag | training/evaluation run | set at creation |
   | `guardian.training_run_id`, `guardian.training_experiment` | tag | evaluation run | links across experiments to training run |
   | `guardian.sagemaker_job_name`, `guardian.backend`, `guardian.compute_mode`, `guardian.training_status` | tag | training run | set at submission; status mutable during polling |
   | `guardian.model_repo`, `guardian.model_revision`, `guardian.model_version`, `guardian.quant`, `guardian.base_model`, `guardian.base_model_revision` | tag | training/evaluation run/model reference | set at creation/finalization |
   | `guardian.model_package_group`, `guardian.model_package_arn`, `guardian.training_type`, `guardian.sequence_length` | tag | SFT training run | explicit/outcome; no HF revision assumption |
   | `guardian.prompt_name`, `guardian.prompt_version`, `guardian.prompt_alias`, `guardian.prompt_sha256` | tag | training/evaluation run | immutable |
   | `guardian.dataset`, `guardian.dataset_source`, `guardian.dataset_uri`, `guardian.dataset_split`, `guardian.dataset_sha256`, `guardian.dataset_bytes` | tag | training/evaluation run | omitted/null-semantic when unavailable (e.g., S3 reuse) |
   | `guardian.eval_run_id` | tag | trace tags/metadata | links trace to evaluation run |
   | `trace_id`, `tokenize_ms`, `completion_ms` | additive row fields | `rows.jsonl` row artifact | optional; trace/row cross-reference |

   The existing bare evaluation params (`dataset`, `split`, `model_repo`,
   `sample`, `seed`, sampling/context settings, etc.) remain logged by the
   evaluation adapter for backward compatibility; new `guardian.*` keys
   supplement rather than replace them. Immutable run-defining inputs and
   training hyperparameters/tuning flags are logged as MLflow params (as
   existing eval params are), numeric aggregate/slice/training timing values as
   metrics, and cross-entity/search references as tags. Params are immutable;
   tags and training status/timing metrics may be updated while a run is
   in progress, then frozen at termination. Nullable fields (for example
   SHA/row counts under S3 dataset reuse) are omitted or explicitly
   null-semantic; the default HF `dataset` id is never treated as authoritative
   for reused S3 datasets. Existing `guardian.run_type=evaluation` discovery
   and old runs remain valid. Tag/param length limits are respected when
   serializing warnings/metadata.

7. **Make the local MLflow workflow explicit and laptop-friendly.**
   - Default store behavior remains local: SQLite `mlflow.db` + file artifact
     root `mlruns/<experiment_id>` relative to the working directory, matching
     the existing five runs; `GUARDIAN_MLFLOW_TRACKING_URI` /
     `--mlflow-tracking-uri` continue to override for a local HTTP server or
     remote server. The README documents the exact `mlflow server` / `mlflow ui`
     recipe with explicit backend and artifact roots, and warns that the
     default SQLite path is working-directory-relative unless configured.
   - When the MLflow UI/server is in use, the documented workflow points
     Guardian at `http://127.0.0.1:5000` so all clients share one store; when
     no server is running, direct local SQLite logging still works (fail-open).
     Guardian does not supervise the server; the README documents the explicit
     local server start/reuse command, and any presentation/UI lifecycle is
     deferred to a separate decision.
   - Resource guardrails are part of the contract: trace emission is
     bounded/configurable per the Phase 1 trace settings above (default cap
     `1000` traced rows per eval run; no per-row traces for training corpora),
     large payloads stay out of MLflow, and local store growth/retention is
     documented. Optional remote deployments can use the same tracking URI
     interface without changing Guardian domain code. The local store must use
     SQLite (or another SQL backend/server) rather than a `file:` tracking URI
     for prompt/model-registry/tracing features; FileStore remains at most a
     degraded basic-run-logging fallback. `mlflow.db*` and `mlruns/` are
     added to repository ignore rules (or the store is documented outside the
     worktree) so local traces/artifacts cannot be committed accidentally.
   - **Dependency packaging policy:** full `mlflow` is the local server/UI
     distribution, not a Guardian library dependency. The owner runs it as an
     isolated `uv tool` installation (pin the same 3.18.x version, for example
     `uv tool install mlflow==3.18.2`), so the 20+ server/data dependencies
     (Flask, SQLAlchemy, Alembic, pandas, pyarrow, matplotlib, scikit-learn,
     docker, etc.) stay out of Guardian's base install. Guardian base runtime
     declares `mlflow-skinny` + `mlflow-tracing` (bounded
     `>=3.18.2,<3.19` or lockfile-pinned exact versions) after a clean-env
     capability test verifies all required client/tracking/tracing/GenAI/
     prompt/model/dataset APIs. Verified caveat from an isolated test:
     `mlflow-skinny` + `mlflow-tracing` alone could not open a direct SQLite
     tracking/model-registry store (`UnsupportedModelRegistryStoreURIException`)
     because SQLAlchemy-backed store dependencies are absent. Therefore either
     (a) route Guardian writes through the local `uv tool` `mlflow server`
     over HTTP (preferred default for full features), or (b) add the minimal
     SQL store dependencies (SQLAlchemy/Alembic or whatever the capability test
     proves) to the base runtime for serverless direct-SQLite logging, or
     (c) keep full `mlflow` only in a dev/test tooling environment. If Phase
     0/1 finds a required capability missing from the slim distributions,
     promote only the proven minimum or full `mlflow` and record the
     reason/footprint in the implementation evidence. Imports stay lazy in the
     adapter, failure remains fail-open at the application facade, and
     `--no-mlflow` skips all clients/writes regardless of which distribution is
     installed.

8. **Adopt the platform in staged phases, each independently testable:**
   - **Phase 0 — Boundary extraction:** introduce ports/domain/facade/adapter
     packages; migrate existing evaluation logging; preserve current CLI/env/
     experiment/artifact behavior; add fake/no-op adapters and offline tests;
     keep `mlflow_eval.py` as a compatibility facade with no direct `mlflow`
     imports (or explicitly update existing tests that monkeypatch
     `guardian.eval.log_evaluation_run` and
     `guardian.dashboard.discover_mlflow_runs`); ensure the caller/facade
     owns fail-open exception handling.
   - **Phase 1 — Evaluation observability:** extend `EvalArgs`/`EvalRecord`
     and rows serialization; add enriched eval metadata, flattened slice
     metrics, prompt registration/version/alias metadata, evaluation
     datasets/expectations, bounded per-row traces with explicit experiment
     binding, AnyIO-safe context, flush/readback verification, and
     `mlflow.log_expectation`/`mlflow.log_feedback` (or diagnostic
     `mlflow.genai.evaluate`) assessment spike; document the local MLflow
     server/store recipe; add local-store ignore rules (`mlflow.db*`,
     `mlruns/`) or out-of-worktree store configuration. Confirm the MLflow UI's
     GenAI Overview/Traces/Evaluation runs become populated.
   - **Phase 2 — Training and model lineage:** add shared MLflow flags/settings
     to training CLI; implement local training-run logging (preview/dataset/
     job/HF branch/terminal status, tuning flags, S3-reuse null semantics,
     explicit revision resolution, SFT backend fields, `on_poll` updates,
     no-wait/crash reconciliation); model-version external-reference
     registration/aliases; lineage tags linking training → model →
     prompt/dataset → evaluation → traces.
   - **Phase 3 — Optional diagnostics:** MLflow custom scorers/judges,
     Issues/Review/Sessions/Playground/Assistant workflows where they add
     concrete value; AI Gateway, MCP/Skills registry, and agent-harness
     features are out of scope unless separately justified.

9. **Explicit non-goals for this decision:**
   - Replacing Guardian's strict JSON evaluation harness/metrics or promotion
     gates with MLflow scorers/judges/agent evaluation; replacing the gate is a
     separate decision after evidence.
   - Providing a heavy multi-service observability stack, external database,
     object store, or hosted MLflow requirement for default local use.
   - Copying model weights or raw datasets into MLflow artifacts.
   - Tracing full training corpora or adding MLflow to the SageMaker remote
     container by default.
   - A generic pluggable tracking framework (Strategy/Registry/Observer
     abstraction) with no second backend.
   - Using an MLflow `file:`/FileStore tracking URI for prompt/model-registry/
     tracing features; SQLite (or a server-backed SQL store) is required for
     those surfaces.
   - Presentation/UI integration (IDE/webview/iframe or UI client), deferred
     to a separate ADR.
   - Live training metric streaming, automatic model promotion, or production
     live-traffic monitoring.

## Design Invariants

1. **Dependency direction:** Guardian domain/application modules and the
   `mlflow_eval.py` compatibility facade import Guardian-owned ports/value
   objects, never `mlflow.*`. Only adapter modules under
   `training/src/cerberus_training/adapters/mlflow/` import MLflow SDK modules.
2. **Local-first:** the default store is local SQLite + local file artifacts
   and the default local workflow requires no network beyond loopback; a
   lightweight local `mlflow` server is sufficient for UI/tracing/eval/prompt/
   model views. Remote tracking is optional and configured through explicit
   URI/env settings.
3. **Canonical local artifacts and fail-open ownership:** `summary.json` and
   `rows.jsonl` are written before/independently of MLflow into the configured
   output directory (default `guardian-results/<run>/`). Adapters raise typed
   errors; the application facade/caller owns fail-open catching/warning for
   evaluation and training orchestration so local outputs survive. `--no-mlflow`
   disables evaluation/training client creation and writes; the read-only
   dashboard discovery path has no `--no-mlflow` flag and retains its own
   error handling. `--dry-run`/cancelled reporting creates no MLflow records.
4. **Metric authority:** Guardian's deterministic metrics/slices remain the
   promotion source of truth. MLflow mirror metrics, slice metrics, traces,
   scorers, and judges are observability/diagnostics unless a future ADR
   explicitly changes the gate.
5. **No secrets or bulk payloads in MLflow:** HF_TOKEN, AWS credentials,
   tracking-server credentials, raw secrets, model weights, and raw training/
   evaluation datasets are never written to MLflow params/tags/artifacts/
   traces. Sanitize URLs (strip userinfo from `base_url`), reuse
   `redact_value`/`redact_text` for diagnostics/environment/preview metadata,
   and treat `summary.json`/`rows.jsonl` artifacts as subject to the capture
   setting: synthetic validation rows may be logged with redacted I/O by
   default, while live/local tool-call datasets require metadata-only or
   explicit redaction/opt-in before rows/traces are attached. Tracking URI
   credentials are redacted from errors/UI.
6. **Artifact references, not duplication:** model versions and training/
   evaluation lineage use Hugging Face repo/branch/revision, S3/local paths,
   digests, sizes, and dataset identifiers. Small summary/rows artifacts
   (subject to capture/redaction) and prompt templates are allowed.
7. **Backward compatibility:** existing `guardian-eval` flags/env/settings,
   `guardian-eval` experiment name, `guardian.run_type=evaluation` filter, old
   runs, local output formats, and offline tests remain valid; schema additions
   are additive.
8. **Stable lineage keys:** the documented `guardian.*` keys and their meaning
   are versioned and covered by adapter/schema tests; provider-specific IDs
   live behind port methods and do not leak into domain callers.
9. **Trace volume/context bound:** per-row evaluation traces default to a
   deterministic cap of `1000` rows per run (`--mlflow-trace-max-rows`,
   `0` disables), are explicitly bound to the configured experiment, propagate
   context safely across AnyIO workers, and flush before exit/readback;
   training corpora are never traced row-by-row; local storage growth and
   retention guidance are documented and tested for the small/medium eval
   tracks.
10. **No hidden coupling to MLflow internals:** the Guardian ports describe
    Guardian use cases (log evaluation, emit trace, register prompt, register
    model version, record training run, query lineage), not raw MLflow entity
    CRUD; the MLflow adapter is the only place that maps to/from MLflow
    internals and can be upgraded within a bounded tested version range (for
    example `>=3.18.2,<3.19` or lockfile-pinned exact versions).
11. **Local server is external by default:** Guardian documentation owns
    the start command and SQLite store/artifact roots; the server process is
    not embedded into evaluation subprocesses and is not required for offline
    unit tests or core evaluation. The local SQLite store and artifact
    directory must be ignored by Git or placed outside the worktree.

### Consequences

- **Good:**
  - The MLflow UI becomes populated with meaningful Guardian traces,
    evaluation runs, prompt versions, model versions, datasets, and training
    lineage instead of a five-row metrics table.
  - Per-row tracing and evaluation datasets make error analysis (hard slice,
    false approves, typosquats, malformed decisions) inspectable without
    custom scripts; the MLflow assistant/Reviews can operate on real data.
  - Prompt and model version lineage makes quantization/vocab-pruning/prompt
    comparisons reproducible and auditable.
  - Local-first architecture remains single-process/laptop-friendly; no
    multi-VM alternative or hosted service is required.
  - Hexagonal ports/adapters keep MLflow replaceable/isolatable, offline tests
    fast and deterministic, and align Guardian with Reflex's clean architecture.
  - Staged phases deliver value incrementally while preserving existing guards.
- **Bad / risks:**
  - More code/indirection than direct `MlflowClient` calls; small Guardian has
    to maintain ports, domain models, adapter tests, and schema compatibility.
  - MLflow 3.18 GenAI/tracing/model APIs are evolving; bounded version pinning
    and adapter isolation reduce but do not eliminate version drift.
  - The local SQLite tracking store + artifact directory can grow with
    traces/artifacts; need bounded tracing, retention guidance, Git ignore
    rules, and awareness of SQLite concurrency limits.
  - Full `mlflow` would add substantial transitive server/data dependency
    weight; the `mlflow-skinny` + `mlflow-tracing` split is preferred only if
    capability verification passes.
  - Tracing overhead/serialization per row and async-worker context handling
    (spans, flush/readback) add evaluation complexity.
  - Local server orchestration remains manual; users can still point at the
    wrong store/artifact path.
  - Redaction/privacy of trace inputs/outputs requires ongoing care if Guardian
    later evaluates live/real tool calls; synthetic eval data is safer.
  - Mapping Guardian's strict JSON harness onto MLflow evaluation/scorer
    concepts must not introduce a second metric authority.
- **Neutral:**
  - MLflow GenAI scorers/judges, Issues/Review/Sessions/Playground/Assistant,
    Model Registry promotion gates, AI Gateway, MCP/Skills, and remote
    MLflow remain optional/exploratory surfaces; AI Gateway/MCP/Skills are
    out of scope.
  - The existing FastAPI results dashboard remains the local deterministic
    comparison surface; MLflow UI complements it.
  - The dependency split (`mlflow-skinny` + `mlflow-tracing` base client vs
    full `mlflow` installed as an isolated `uv tool` for the local server/UI)
    is a packaging detail that can be adjusted without changing domain ports
    if capability verification requires it.

### Confirmation

1. **Port/adapter contract tests (offline):**
   - fake/no-op adapters satisfy every port; no `mlflow` import occurs in
     domain/application modules, the `mlflow_eval.py` compatibility facade, or
     when `--no-mlflow` is set; existing monkeypatch seams
     (`guardian.eval.log_evaluation_run`,
     `guardian.dashboard.discover_mlflow_runs`) are preserved or explicitly
     migrated in the same change;
   - eval/training services use only port interfaces; adapter mapping tests
     cover run specs, metrics/slices, tags/params, lineage keys, prompt/model
     references, and error/redaction behavior;
   - application facade/caller fail-open tests prove canonical local artifacts
     are written even when adapter methods raise, adapters surface typed
     errors, and dry-run/cancelled training performs no platform writes.
2. **Real local MLflow integration tests (no network):**
   - use a temporary SQLite tracking URI + temporary artifact root with bounded
     MLflow 3.18.x (never a `file:` tracking URI for prompt/model/tracing
     tests): write/read an evaluation run, prompt version/alias
     (`register_prompt` + `set_prompt_alias`), dataset reference, model
     version/alias with an external HF/S3 source reference (no local weight
     copy), training run status, and lineage tags;
   - emit at least one evaluation-row trace with explicit experiment binding,
     flush asynchronously, read the persisted trace back by saved ID within a
     bounded deadline, verify expected root/child spans and attributes, and
     verify `mlflow.log_expectation`/`mlflow.log_feedback` or diagnostic
     `mlflow.genai.evaluate` records populate the GenAI UI pages; verify trace
     cap/capture-mode behavior for large/skipped cases;
   - confirm no model weight or raw dataset payload is copied into the local
     artifact root by the tracking contract.
3. **CLI/settings tests:** existing MLflow flags/env continue to reach eval/ui/
   dashboard; new evaluation/training MLflow flags/settings (`--mlflow*` on
   train, trace enable/cap/capture, EvalArgs model repo/revision, EvalRecord
   optional trace/latency fields) use validated defaults and diagnostics;
   `--dry-run`/`--no-mlflow` tests remain green; old `guardian-eval` runs and
   legacy bare params/discovery remain compatible.
4. **Local resource smoke:** start a single local `mlflow` server against the
   working SQLite tracking store + artifact root; run a 100-row evaluation and
   a larger evaluation producing at most the default trace cap (for example
   500–1000 traced rows, not 5,000 traced rows); verify UI pages populate
   (Overview/Traces/Evaluation runs/Datasets/Prompts/Model registry) without
   external services or material latency regression; measure/record local store
   growth, Git ignore/out-of-worktree configuration, and retention/cleanup.
5. **Docs/decision gate:** README documents the local server/UI recipe (with
   explicit SQLite backend and artifact root), store/artifact paths and Git
   ignore rules, dependency split/version bound, port/adapter layout, lineage
   key table, redaction/capture rules, trace caps/retention; mark this ADR
   `Accepted` after Phase 0/1 contracts and tests are validated (with later
   phases tracked against the same decision). If MLflow dependency/API or
   local resource constraints block a phase, record the revised boundary
   before proceeding.

### Proposed Solution Outline

```text
training/src/cerberus_training/ports/              # Guardian-owned tracking domain ports/value objects
  tracking.py                              # run/param/metric/tag/artifact/dataset refs
  tracing.py                               # bounded evaluation trace/span contract
  prompts.py                               # prompt version/alias/digest refs
  models.py                                # model version/alias/lineage refs
  evaluation.py                            # eval dataset/expectation/scorer refs

training/src/cerberus_training/adapters/mlflow/    # only package importing mlflow.* / MLflow SDK
  client.py                                # URI/client resolution, lazy import, redaction, typed errors
  tracking.py                              # runs, params, metrics, tags, artifacts
  tracing.py                               # per-row traces/spans + flush/readback
  prompts.py                               # mlflow.genai prompt registry/alias mapping
  models.py                                # model-version/logged-model/alias/lineage mapping
  evaluation.py                            # datasets/expectations/scorers/assessments mapping
  noop.py                                  # Null Object adapter for --no-mlflow/offline

training/src/cerberus_training/tracking.py         # application facade over ports + Null Object/fail-open
training/src/cerberus_training/mlflow_eval.py      # compatibility facade/wrappers (no mlflow imports; preserves test patch points)
training/src/cerberus_training/eval.py             # captures provenance; logs enriched run + bounded traces
training/src/cerberus_training/training/           # local orchestrator logs training run lifecycle
training/src/cerberus_training/resources/context_prompt.txt  # git source of prompt; registered by prompt adapter
training/README.md                        # local server/UI/store recipe + lineage/schema docs
training/tests/                           # fake/no-op + temp-SQLite/tracing integration tests
```

Flow (evaluation):

```text
guardian-eval --model-repo <repo>:<quant> ...
  -> Guardian eval harness builds prompt + evaluates rows (canonical metrics)
  -> writes guardian-results/<run>/summary.json + rows.jsonl
  -> GuardianTracking facade (ports)
       -> MLflow adapter: create/update guardian-eval run
       -> log provenance params/tags + aggregate/slice metrics + small artifacts
       -> register/resolve prompt version (and record prompt digest)
       -> emit bounded per-row evaluation traces/spans; flush/read back IDs
       -> record model repo/revision/quant + training lineage tags when known
  -> fail-open warning if MLflow unavailable; local artifacts untouched
  -> MLflow UI reads the enriched store (presentation UI integration deferred)
```

Flow (training + lineage):

```text
guardian-eval train --yes ...
  -> local preview + dataset export + SageMaker submission (no dry-run writes)
  -> GuardianTracking facade -> guardian-train run (settings/dataset/S3/job/HF branch)
  -> poll/outcome updates terminal status/timing
  -> evaluation of resulting HF branch records training_run_id + model revision
  -> MLflow UI can navigate training -> model version -> prompt/dataset -> eval -> traces
```

Suggested staged implementation order:

1. Extract ports/domain/facade/adapters and migrate existing eval logging with
   regression tests; add local temp-SQLite integration test and Null adapter.
2. Enrich evaluation runs with provenance + slice metrics + prompt registration;
   add bounded per-row traces and verify local UI Overview/Traces/Evaluation
   pages populate; document local `mlflow server` command.
3. Add training-run logging and model-version/alias/lineage references for HF
   branches/GGUFs; validate training → eval linkage on a smoke run.
4. Evaluate optional MLflow scorers/judges/Issues/Review/Sessions/Playground/
   Assistant workflows against real Guardian data; defer AI Gateway/MCP/Skills
   unless separately justified.

## Pros and Cons of the Options

### Option 1: Local-First MLflow Platform Behind Hexagonal Ports/Adapters (Selected)

- **Good**, because it unlocks tracing, evaluation datasets/scorers, prompt
  versions, model registry/lineage, training runs, and the MLflow UI while
  respecting the laptop-first single-service resource envelope.
- **Good**, because the ports/adapters boundary mirrors Reflex's clean
  architecture and isolates MLflow API drift; offline tests and fail-open
  behavior stay simple.
- **Good**, because the existing Guardian deterministic harness/metrics remain
  canonical, so richer observability does not risk the promotion contract.
- **Neutral**, because staged delivery adds several phases/schema work but each
  phase is independently valuable and testable.
- **Bad**, because it adds code surface (ports/adapters/domain mappings,
  schema/lineage contracts) and maintenance for schema/version compatibility.
- **Bad**, because SQLite tracking-store + artifact growth and redaction
  practices require operational discipline.

### Option 2: Status Quo — Flat Evaluation-Only Run Logging

- **Good**, because there is no new code, dependency, or schema to maintain.
- **Bad**, because training runs, per-row behavior, prompts, model versions,
  and lineage are invisible in MLflow; the UI remains mostly empty
  onboarding surfaces.
- **Bad**, because the existing “1 of 99 facilities” gap persists and MLflow
  cannot act as the local platform the owner wants.

### Option 3: Make MLflow GenAI Evaluation/Scorers the Primary Evaluation Framework

- **Good**, because MLflow's GenAI evaluation/traces/scorers UI would be
  populated natively and some evaluation code could eventually shrink.
- **Bad**, because it would change Guardian's strict JSON evaluation contract
  and promotion gate, introducing a second metric authority and coupling to
  MLflow scorer/judge APIs before evidence justifies it.
- **Bad**, because LLM-judge/scorer-based evaluation has different semantics
  and cost/credentials than Guardian's deterministic strict-JSON harness.
- **Neutral**, because custom Guardian scorers can still be added as
  diagnostic surfaces after the platform contract exists.

### Option 4: Pattern-First Pluggable Tracking Framework (Strategy/Registry/Observer)

- **Good**, because a tracker port with multiple adapters and live event hooks
  would make alternate backends and real-time UIs easier.
- **Bad**, because there is no second backend/consumer yet; adding a Strategy
  registry/Observer event bus now creates abstraction and tests for speculative
  futures.
- **Neutral**, because the thin Ports & Adapters/Adapter/Facade/Null design can
  later be refactored into a formal port if a second backend appears.

### Option 5: Heavier External Observability Stack (Langfuse/LiteLLM/OTel-style)

- **Good**, because such platforms may have richer LLM observability features
  out of the box and multi-user hosted capabilities.
- **Bad**, because the observed alternatives require multiple services/VMs and
  external infrastructure, conflicting with the local laptop resource budget
  and the owner's explicit preference for MLflow's lightweight local runtime.
- **Bad**, because it adds a second source of truth and operational cost while
  MLflow already fits the local single-process model.

### Option 6: Require a Hosted/Managed MLflow Server

- **Good**, because a shared HTTP server solves concurrent/multi-user tracking
  and gives a stable UI/artifact store.
- **Bad**, because it adds infrastructure/cost/credentials and breaks the
  local-first/offline workflow; remote tracking should remain optional.

### Option 7: Local Files Only, No MLflow

- **Good**, because the configured output directory JSON (default
  `guardian-results/`) and the FastAPI dashboard already support deterministic
  comparison and row inspection.
- **Bad**, because it loses MLflow's trace/evaluation/prompt/model UI and
  lineage/search capabilities without providing a viable alternative in the
  local resource envelope.

## More Information

- [MLflow documentation](https://mlflow.org/docs/latest/) — tracking, tracing,
  GenAI evaluation, prompt registry, model registry, datasets, and local
  server/UI workflows.
- Installed MLflow `3.18.2` API surface observed in Guardian's environment
  includes `mlflow.genai.evaluate`, `mlflow.genai.register_prompt`,
  `mlflow.genai.load_prompt`, `mlflow.genai.scorers`, `mlflow.genai.judges`,
  `mlflow.genai.datasets`, top-level `mlflow.start_span` /
  `mlflow.update_current_trace` (with `mlflow.tracing.fluent` helpers;
  `mlflow.tracing` itself does not expose those two names directly),
  `mlflow.log_expectation`, `mlflow.log_feedback`,
  `mlflow.flush_trace_async_logging`, `mlflow.search_traces`,
  `mlflow.get_trace`, `mlflow.data` dataset logging, model
  registry/logged-model entities, and the MLflow server/REST API used by the
  UI.
- Local MLflow server recipe for MLflow 3.18.2 (run from the repository root
  sharing the existing local store; experiment artifact locations are absolute
  once created, e.g. `file:C:/Projects/Cerberus/mlruns/1`):

  ```powershell
  mlflow server --backend-store-uri sqlite:///mlflow.db --default-artifact-root ./mlruns
  ```

  The default SQLite backend is required for prompt/model-registry/tracing
  features; a `file:`/FileStore tracking URI does not support prompt/model
  linking and is at most a degraded run-logging fallback. The owner installs
  full `mlflow` via an isolated `uv tool` (not as a Guardian project
  dependency), pinned to the same `3.18.x` line as Guardian's slim client
  packages; verify with `uv tool list` / `mlflow --version` and upgrade both
  together.
- Local MLflow UI observations (2026-12-30): `guardian-eval` Overview in GenAI
  mode shows “Send your first trace to MLflow” onboarding with the Trace →
  Analyze → Eval/Test → Monitor walkthrough; sidebar exposes Traces, Issues,
  Dashboard, Sessions, Judges, Review, Datasets, Evaluation runs, Playground,
  Prompts, Agent versions, AI Gateway; Model training mode adds Model registry;
  AI Registry has empty Prompts/MCP/Skills. The five existing evaluation runs
  (`90c57f63`, `835532b2`, `49dead5c`, `abc92ce3`, `333cdad6`) are the only
  populated data in `sqlite:///.../mlflow.db` with artifact root `mlruns/1`.
- Current implementation:
  `training/src/cerberus_training/mlflow_eval.py` (flat eval logging/discovery),
  `training/src/cerberus_training/eval.py` (evaluation harness),
  `training/src/cerberus_training/metrics.py` (canonical metrics/slices),
  `training/src/cerberus_training/dashboard.py` (local dashboard + MLflow summary table),
  `training/src/cerberus_training/training/plan.py` (training preview/dataset/S3/HF
  branch metadata), `training/src/cerberus_training/training/remote/entrypoint.py`
  (remote training/GGUF export).
- Existing architecture references:
  `reflex/reflex/ports/` and `reflex/reflex/adapters/` (hexagonal boundary
  precedent), `reflex/DESIGN.md` (ports/adapters dependency rules: `ports/` and
  `model/` contracts, `adapters/` provider-only imports, `app/` never imports
  adapters). Presentation/UI integration is deliberately deferred to a separate
  ADR.
- Related decisions: [ADR 0016](0016-guardian-autoround-gguf-quantization.myst.md)
  (quantization benchmark evidence that benefits from model-version lineage),
  [ADR 0012](0012-reflex-analyzer-port-and-boundary.myst.md) and
  [ADR 0013](0013-reflex-evaluation-port-and-boundary.myst.md) (ports/adapters
  and boundary typing precedents).
