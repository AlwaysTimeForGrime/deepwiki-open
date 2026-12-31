# Guardian MLflow Platform Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Implement ADR 0017's local-first MLflow platform contract for Guardian: a hexagonal tracking/tracing/prompt/model/evaluation boundary, enriched evaluation and training lineage, bounded tracing, and slim client dependencies.

**Architecture:** Guardian owns `guardian.ports` interfaces and domain value objects; `guardian.adapters.mlflow` implements them using MLflow 3.18.x; `guardian.tracking.GuardianTracking` is the application facade with fail-open behavior and a Null adapter for disabled MLflow. Existing `mlflow_eval.py` remains a compatibility facade (no direct `mlflow` imports), and existing `guardian-eval` / `guardian-eval train` flows gain additive metadata/lineage while preserving local artifacts and old tests.

**Tech Stack:** Python 3.12, Pydantic settings, MLflow 3.18.2 (client `mlflow-skinny` + `mlflow-tracing`; full `mlflow` as dev/server tool), pytest, AnyIO, Typer/Rich, SageMaker v3 SDK.

**Spec:** `docs/ADR/0017-guardian-mlflow-tracking-and-lineage.myst.md`

## Global Constraints

- Do not edit or revert the user's pre-existing working-tree changes; build on them.
- `guardian/src/guardian` domain/ports/application modules must not import `mlflow.*`; only `guardian/src/guardian/adapters/mlflow/` does.
- Local `summary.json`/`rows.jsonl` artifacts and Guardian deterministic metrics remain canonical; MLflow failures are fail-open at the application facade/caller.
- `--no-mlflow` disables eval/train writes; `--dry-run` and cancelled training write no MLflow records; never log secrets/model weights/raw datasets.
- Default evaluation output stays `guardian-results/`; default experiments remain `guardian-eval` (eval) and new `guardian-train` (training); legacy bare eval params + `guardian.run_type=evaluation`/`guardian.output_dir` remain compatible.
- Pin MLflow client packages to the tested 3.18.x line; keep full `mlflow` only in dev/gpu/tooling, not base runtime.
- Bounded tracing defaults: `mlflow_traces=True` when MLflow enabled, `mlflow_trace_max_rows=1000`, `mlflow_capture_io=True` for synthetic evals; every eval row trace binds to the configured experiment and flushes before exit.
- Use `mlflow.start_span`/`mlflow.update_current_trace`/`mlflow.tracing.fluent` (not `mlflow.tracing.start_span`).
- Use TDD: write failing tests before implementation changes; keep the existing guardian test suite green.

## Review Focus

1. Existing monkeypatch hooks (`guardian.eval.log_evaluation_run`, `guardian.dashboard.discover_mlflow_runs`) and legacy `log_evaluation_run(..., client=FakeClient)` / `discover_mlflow_runs(..., client=FakeClient)` callers keep working.
2. `--dataset-s3-uri` reuse: nullable rows/approve/deny/sha fields must stay absent/null-semantic and default HF dataset id must not be logged as authoritative.
3. `--output-revision` lineage uses `plan.preview.output_revision`, never `submitted.job_name`; eval command/flag records revision.
4. Fail-open semantics: adapters raise typed errors; application caller/facade catches, warns, and preserves local artifacts; `--no-mlflow` creates no client/store access on write paths.
5. Trace concurrency/binding/flush and capture redaction: traces land in the configured experiment, respect cap/capture, flush/readback works; secrets (`base_url` userinfo, HF/AWS tokens) never logged.

- [ ] **Task 0: Prepare codemap context and TDD setup**
  - Run `scripts/codemap_ctx.py prep guardian --task-text ... --task-solution ... --file ...` for this implementation and record the `_AGENTCTX_*` path.
  - Run existing guardian baseline tests to record current pre-existing passes/failures before edits.
  - Load/use `test-driven-development` for each task below.

- [ ] **Task 1: Ports and Null adapter**
  - Create `guardian/src/guardian/ports/__init__.py`, `tracking.py`, `tracing.py`, `prompts.py`, `models.py`, `evaluation.py` with domain dataclasses and Protocols: `RunRef`, `RunTrackingPort`, `TraceRecord`/`SpanRecord`/`AssessmentRecord` + `TracingPort`, `PromptRef` + `PromptPort`, `ModelVersionRef` + `ModelRegistryPort`, `DatasetRef` + `EvaluationDataPort`.
  - Create `guardian/src/guardian/adapters/__init__.py` and `adapters/mlflow/noop.py` Null implementations.
  - Tests: `guardian/tests/test_ports.py` verify no `mlflow` imports in ports/application modules and Null adapter satisfies protocols/no-ops.

- [ ] **Task 2: MLflow adapter (run tracking, tracing, prompts, models, evaluation data)**
  - Create `guardian/src/guardian/adapters/mlflow/{__init__,client,tracking,tracing,prompts,models,evaluation}.py`; `client.py` resolves URI (CLI/env/MLflow default), lazy imports, sanitizes URLs/redacts via `training/diagnostics.py`, wraps errors in `TrackingError` (`guardian/ports/tracking.py`), and creates `MlflowClient`.
  - Implement run log params/metrics/tags/artifacts/terminate/find-by-tag; trace emission using fluent `mlflow.start_span`/`update_current_trace`, explicit experiment binding, `flush_trace_async_logging`, assessment (`log_expectation`/`log_feedback`) helpers; prompt register/load/alias (`register_prompt`, `set_prompt_alias`); model version external-reference registration/alias; dataset/expectation logging.
  - Tests: `guardian/tests/test_mlflow_adapter.py` (temp SQLite + artifact dir, no network): round-trip run/prompt alias/model version alias with external source/no local weights/trace flush+readback/spans/assessment; fail errors typed; sanitization/redaction; no large payloads.

- [ ] **Task 3: Application facade + compatibility mlflow_eval**
  - Create `guardian/src/guardian/tracking.py` `GuardianTracking` facade over the ports, with fail-open methods for evaluation run logging, trace emission, prompt registration, training run start/update/finish, model version registration, and `--no-mlflow` Null path.
  - Rewrite `guardian/src/guardian/mlflow_eval.py` as a compatibility facade with no `mlflow` imports: keep `log_evaluation_run(args, summary, output_dir, *, client=None)` and `discover_mlflow_runs(...)` signatures; legacy injected-client path preserves old test behavior; real path delegates to `GuardianTracking` and logs enriched provenance/slices/prompt/model/lineage/artifacts; preserve constants/tags.
  - Tests: update/extend `guardian/tests/test_mlflow_eval.py`; verify old tests still pass, fail-open caller behavior, injected fake client mapping, enriched params/slice metrics/tags/artifacts; existing `test_eval.py`/`test_dashboard.py` compatibility.

- [ ] **Task 4: Evaluation data model, settings, CLI flags, and trace wiring**
  - `settings.py`: add `model_revision: str | None = None`, `mlflow_traces: bool = True`, `mlflow_trace_max_rows: int = Field(default=1000, ge=0)`, `mlflow_capture_io: bool = True`; add fields to `EvalArgs` Protocol (`eval.py`).
  - `metrics.py`: add optional `trace_id: str | None = None`, `tokenize_ms: float = 0.0`, `completion_ms: float = 0.0` (and non-serialized `input_text` if needed) to `EvalRecord`; `to_json` additive optional fields only when meaningful (keep existing JSON keys compatible).
  - `eval.py`: populate `model_repo`/`model_revision` params; measure tokenize vs completion latency; bounded per-row trace emission via contextvar/facade helper without breaking existing monkeypatch signature; pass evaluation traces/expectations to tracking; preserve local outputs and fail-open warning.
  - `cli.py`: add `--model-revision` to eval; add `--mlflow-trace/--no-mlflow-trace`, `--mlflow-trace-max-rows`, `--mlflow-capture-io/--no-mlflow-capture-io` options wired through settings; help/meta tests.
  - Tests: `test_settings.py`, `test_metrics.py`, `test_eval.py`, `test_cli.py` new fields/flags + trace-context behavior with fake tracking; existing tests pass.

- [ ] **Task 5: Training MLflow integration and lineage**
  - `training/config.py`: add `mlflow_enabled: bool = True`, `mlflow_tracking_uri: str | None = None`, `mlflow_experiment: str = "guardian-train"`; add MLflow hyperparameters/preview? expose CLI flags on `train_command` (`--mlflow/--no-mlflow`, `--mlflow-tracking-uri`, `--mlflow-experiment`) and merge settings.
  - `training/plan.py`/`ui.py`: preview carries training preview values as before; make `render_training_summary` accept optional `output_revision` and print `--model-revision <revision>`/revision-aware eval invocation (keep old output when not passed? test expects substring `--model-repo ...:Q4_K_M` still present).
  - `cli.py`: after confirmed submission (not dry-run/cancel), start `guardian-train` run via `GuardianTracking` with redacted preview metadata, tuning flags, dataset S3 nullable semantics, explicit `plan.preview.output_revision`, output repo/Branch, job name; update status via `wait_for_job(..., on_poll=...)` and terminate on outcome; handle `--no-wait`/crash (`RUNNING` + `submitted_unmonitored` tag + find by `guardian.sagemaker_job_name`); SFT backend fields + `output_model_package_arn`; model-version external ref/alias registration when appropriate; fail-open warnings.
  - Tests: `test_training_config.py`, `test_training_cli.py`, `test_training_plan.py`, `test_ui.py`, new `test_training_tracking.py` (fake facade/temp SQLite) covering dry-run/cancel no writes, `--no-mlflow`, preview metadata, S3-reuse null fields, output revision semantics, tuning flags, SFT fields, on_poll/outcome/no-wait/duplicate reconciliation, eval command revision.

- [ ] **Task 6: Dependency packaging, ignore rules, docs**
  - `guardian/pyproject.toml`: add base deps `mlflow-skinny>=3.18.2,<3.19`, `mlflow-tracing>=3.18.2,<3.19`; keep full `mlflow` only in dev/gpu with bounded range (or pin exact); update `uv.lock` via `uv lock --project guardian` (verify no unrelated package churn).
  - `.gitignore`: add `mlflow.db*`, `mlruns/` (or document/place store outside worktree); do not delete existing local files.
  - `guardian/README.md`: document local `uv tool` full MLflow server recipe, store/artifact roots, Git ignore/out-of-worktree, dependency split, new flags/settings, lineage keys, prompt/model/tracing behavior, redaction/capture defaults, fail-open/dashboard notes.
  - Tests/docs: run docs checks; update model/tests maybe `test_help` assertions; ensure no hidden import of mlflow from ports/facade.

- [ ] **Task 7: Verification**
  - Run `uv run --project guardian -m pytest guardian/tests -q` (full suite) and fix failures.
  - Run focused temp-SQLite integration test / smoke script verifying enriched eval run, prompt alias, model version ref, trace flush/readback; verify existing local outputs unchanged and no secrets in logged fields.
  - Run `moon run docs:check-generated`, `docs:validate-links`, `docs:test-hygiene` if docs changed; run codemap finalize for implementation context.
  - Do not commit user's unrelated dirty paths; report changed files and verification evidence.
