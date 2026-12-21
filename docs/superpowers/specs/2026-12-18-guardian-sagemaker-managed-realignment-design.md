# Guardian SageMaker Integration Realignment — Design

_Date: 2026-12-18_
_Status: Approved direction (per user annotations on 2026-12-18)_

## Intent

Make the Guardian SageMaker training integration dependable and supportable by
following the documented SageMaker Python SDK v3 patterns and examples, rather
than maintaining a custom interpretation of SDK internals.

The split is explicit:

- `model-trainer` is Guardian's custom training path: arbitrary Hugging Face base
  models, custom hyperparameters, Spot-only compute, Hugging Face upload, and
  optional GGUF export.
- `sft-trainer` is a managed SageMaker SFT path: documented `SFTTrainer` usage
  only — SageMaker Hub model or model package, optional EULA acceptance,
  serverless by default or plain `TrainingJobCompute`, SDK `dry_run=True`
  validation, and SDK job resources for monitoring.

The current `sft-trainer` implementation is brittle because it monkeypatches
`ModelTrainer.from_recipe`, manually manages model package groups through raw
boto3 calls, reimplements CloudWatch log polling, and relies on fake SDK
classes in tests that hide real SDK model resolution and validation behavior.

## Goals

1. Preserve the `model-trainer` custom path and its current safety properties:
   - arbitrary Hugging Face base model
   - custom hyperparameters (`epochs`, `lr`, `batch-size`, `max-seq-length`,
     `completion-only`, `seed`)
   - Spot-only managed compute with hard runtime/wait limits
   - Hugging Face output repo upload and optional GGUF export
   - preview/confirmation/banner safety flow
2. Rewrite `sft-trainer` using only documented SageMaker Python SDK v3 APIs:
   - `sagemaker.train.SFTTrainer`
   - SageMaker Hub model ID or model-package ARN as `model`
   - `accept_eula` passed explicitly
   - serverless by default (`compute=None`), or explicit plain
     `TrainingJobCompute(instance_type=..., instance_count=...)`
   - `TrainingType.LORA` or `TrainingType.FULL` configurable
   - `trainer.train(dry_run=True)` validation support
   - `TrainingJob` SDK resource for status/outcome; SDK trainer log streaming
   - no `ModelTrainer.from_recipe` monkeypatch
   - no raw boto3 `describe_model_package_group` / `create_model_package_group`
   - no custom CloudWatch log-group polling or raw `describe_training_job`
     wrappers
   - no Spot claim or Spot workaround for managed SFT
3. Validate every training argument and surface structured diagnostics:
   - field/flag name, supplied value (secrets redacted), expected constraint,
     applicable backend, and concrete fix/flag hint
   - backend-specific applicability (ignored/unsupported flags reported clearly)
   - provider/SDK failures preserve actionable context (operation, error code,
     message, request ID, resource identifiers, region) and root cause
4. Use real SDK objects and boundary-level stubs in tests:
   - stop replacing `SFTTrainer`/`ModelTrainer`/`Session` classes wholesale
   - construct real SageMaker SDK request/config objects so serialization,
     validation, required parameters, and model resolution run
   - fake only the HTTP/AWS client boundary (botocore `Stubber` or equivalent;
     mocked HTTP transport for Hugging Face)
   - add opt-in local-container smoke test for the custom remote training script
   - add opt-in live AWS `dry_run=True` smoke test for release checks
5. Use a SageMaker-supported Python version rather than pinning `sagemaker`:
   - downgrade Guardian's Python requirement from 3.14 to 3.12 (newest SDK-v3
     documented support is 3.10–3.12)
   - keep `sagemaker>=3` unpinned
   - regenerate the uv lock/environment and run the full suite under 3.12
6. Do not hardcode or prescribe a single base model:
   - `base_model` remains user-configurable
   - `model-trainer` accepts HF repo IDs; `sft-trainer` accepts SageMaker Hub
     model IDs or model-package ARNs
   - examples/tests use configurable official Hub models (e.g. public Qwen-family
     or official JumpStart example IDs), not a Guardian-specific assumption.

## Non-goals

- No DPO, RLVR, RLAIF, MultiTurnRL, CPT, or HyperPod backends in this pass.
- No model import/registration into SageMaker Hub or creation of a Guardian
  model package artifact from `model-trainer`.
- No Spot support for managed SFT. If Spot is mandatory, use `model-trainer`.
- No pinning of `sagemaker`.
- No changes to evaluation, export-sft, dashboard, server, or existing
  non-training Guardian settings unless required by the Python 3.12 change.
- Do not commit or push.

## Anti-goals

- Tests that pass only because SDK classes are replaced by hand-written fakes.
- Monkeypatching private SDK internals such as `ModelTrainer.from_recipe`.
- Claiming Spot support where SageMaker's documented managed trainer API does not
  expose it.
- Hiding or discarding provider error details in generic messages.
- Silently ignoring flags that do not apply to the selected backend.
- Printing tokens, credentials, or secret values in previews or diagnostics.

## Approaches considered

1. **Patch the existing `sft-trainer` wrapper and keep the monkeypatch.**
   Rejected: still depends on private internals and fake-SDK tests; the
   documented SDK path cannot be validated honestly.
2. **Split the backends along documented SDK boundaries and test at the
   botocore/HTTP boundary** (chosen).
   `model-trainer` keeps the custom Spot path; `sft-trainer` becomes a thin
   configuration/validation layer over documented `SFTTrainer`; validation and
   diagnostics are shared; tests exercise real SDK objects with boundary stubs.
3. **Replace all training with raw AWS APIs or invent an internal adapter for
   every SageMaker call.**
   Rejected: rewrites and duplicates SDK behavior and increases maintenance
   surface; the official SDK already supplies the supported contracts.

## Design details

### 1. Backend split and configuration

Keep two backends: `model-trainer` and `sft-trainer`.

New/updated settings and CLI flags (names may be tuned during planning, but
semantics are fixed):

- `--base-model`: generic, backend-aware model identifier.
  - `model-trainer`: Hugging Face model/repo ID.
  - `sft-trainer`: SageMaker Hub model name or model-package ARN.
  - No Guardian-specific model validation. If the SDK rejects the value, emit a
    diagnostic with the supplied value and remediation (for example, list
    supported models via `SFTTrainer.list_supported_models()`).
- `--compute-mode {serverless,serverful}` (managed SFT only; default
  `serverless`):
  - `serverless` → `compute=None`
  - `serverful` → `TrainingJobCompute(instance_type=settings.instance_type,
    instance_count=1)`
  - For `model-trainer`, any non-default explicit value is rejected with a
    diagnostic; `model-trainer` always uses custom Spot `Compute`.
- `--sft-training-type {lora,full}` (managed SFT only; default `lora`, matching
  SDK default). Maps to `TrainingType.LORA` / `TrainingType.FULL`.
- `--accept-eula/--no-accept-eula` (managed SFT only; default `false`): passed
  to `SFTTrainer(accept_eula=...)`. Diagnostic tells the user to pass
  `--accept-eula` if the SDK reports a gated model needs EULA acceptance.
- Existing `--model-package-group` remains for managed SFT (default
  `guardian-sft-models`); serverless requires a non-empty group. For serverful
  SFT it is not used by the documented path, so the preview marks it ignored or
  validation warns if explicitly provided.
- `--max-run` / `--max-wait`: mapped to `StoppingCondition` for both backends;
  existing positive/greater-than validation remains. Help text no longer calls
  `--max-wait` Spot-only.
- Existing backend-specific flags (`--export-gguf`, `--quant`,
  `--completion-only`, custom hyperparameters, `--output-repo`) remain
  `model-trainer` behavior. Incompatible values for `sft-trainer` produce clear
  validation errors or preview warnings.

The preview is backend-aware:

- `model-trainer`: existing custom payload, Spot=True, hyperparameters,
  environment, image/source, HF repo/GGUF info.
- `sft-trainer`: model source, Hub/package identifier, EULA flag, compute mode
  (Spot=False), serverless or instance type/count, training type, sequence
  length bucket, model package group (when applicable), S3 paths, warnings.
- Applied/ignored argument notes are shown where useful.
- Secrets remain redacted; exact preview banner and confirmation behavior are
  preserved.

### 2. Managed `sft-trainer` submission flow

Implement `build_sft_trainer(plan, session)` and `submit_sft_trainer(plan, ...)`
as a thin layer over real SDK objects:

```python
trainer = SFTTrainer(
    model=settings.base_model,
    training_type=training_type,
    model_package_group=settings.model_package_group,  # serverless path
    training_dataset=plan.locations.training_data_uri,
    s3_output_path=plan.locations.output_s3_uri,
    compute=compute,  # None (serverless) or TrainingJobCompute
    stopping_condition=stopping_condition,
    sequence_length=sequence_length_bucket(settings.max_seq_length),
    accept_eula=settings.accept_eula,
    role=settings.sagemaker_role_arn,
    base_job_name=plan.job_name,
    sagemaker_session=sdk_session,
)
```

- Drop `_enforce_spot_sft_recipe`, `_force_spot_compute`,
  `resolve_model_package_group_arn`, and all manual model package group API
  calls.
- For serverless model package group management, use only SDK resource APIs
  (`ModelPackageGroup.get` / `.create`) or pass the resolved group/ARN to
  `SFTTrainer`; never raw boto3 group calls. Group creation is a write and
  happens only after confirmation (or explicitly in the opt-in live smoke test
  setup); dry-run must not create resources.
- Dataset preparation remains the existing train-split export to local JSONL;
  upload to the plan's S3 input URI after confirmation (as today). For serverless
  CloudWatch/S3 permissions follow existing preflight; no data format change.
- `submit_sft_trainer` accepts `dry_run` and calls
  `trainer.train(wait=False, dry_run=dry_run, on_submit=capture)`.
  It returns a small result object containing the real trainer, returned
  `TrainingJob` or `None`, and job name. No job name fabrication when capture is
  absent except safe fallback to plan job name for display.
- CLI `--dry-run` remains write-free by default: local validation + read-only
  preflight + preview/banner, no job submission, no HF repo creation, no S3
  upload, no model registry mutation. SDK `train(dry_run=True)` validation is
  wired into `submit_*` and executed:
  - on real submission after staging/upload, before submitting the job (for
    both backends where supported), and
  - directly by the opt-in live smoke test against an existing S3 dataset path.
  The design note in help/readme explains this distinction so users know how to
  get full provider dry-run validation.
- No Spot flag or monkeypatch anywhere in the managed SFT code path.

### 3. SDK monitoring and logs

- Remove hand-written `describe_training_job` parsing and custom CloudWatch
  log-group queries from the normal SDK paths.
- Build `JobOutcome` from a real `sagemaker.core.resources.TrainingJob`:
  fields `training_job_status`, `billable_time_in_seconds`,
  `training_time_in_seconds`, `failure_reason`,
  `output_model_package_arn`, `training_job_name`.
- After submission, monitor via the returned `TrainingJob` / `TrainingJob.get`
  and `.refresh()` in a bounded poll loop honoring `max_wait`.
- Delegate log streaming to the SDK (`trainer.stream_logs()` for managed SFT;
  SDK job wait/log facilities for custom `ModelTrainer`), not custom boto3
  `filter_log_events` loops. Keep log output best-effort: failures never prevent
  reaching final job status.
- Preserve console job URL, summary fields, exit codes on failed/stopped job,
  and timeout behavior.

### 4. Argument validation and diagnostics

Introduce a shared diagnostic layer used by validators, preflight, backends,
and CLI error rendering:

- `DiagnosticError` (or equivalent) carries:
  - `summary`: short user-facing headline
  - `field` / `flag` (when applicable)
  - `value` (redacted when secret)
  - `expected`: constraint or accepted formats/choices
  - `reason`: underlying cause message
  - `hints`: actionable remediation commands or next steps
  - `context`: safe provider details (`operation`, `service`, `error_code`,
    `request_id`, `http_status`, `region`, `role_arn`, `bucket`, `model`,
    `model_package_group`, etc.)
- CLI renders diagnostics in a readable rich output (headline + key fields +
  hints) instead of raw pydantic/stack gibberish. Existing top-level exception
  handling maps cleanly to exit code 2.
- Validation covers every training argument/constraint, including:
  - types, positivity, ranges, required values, enum choices
  - ARN/region/S3/prefix/bucket formats
  - backend-specific applicability and ignored options
  - model identifier format/source per backend
  - runtime/wait relationships
  - secret redaction
- Provider failure wrapping adds context without losing the original cause:
  - botocore `ClientError` → code/message/request ID/operation/resource hints
  - AWS SDK role validation errors → role/region/trust/permission hints
  - Hugging Face HTTP/API errors → repo/model/dataset/token-role hints
  - SDK model resolution/EULA/model-group/S3 path errors → specific corrective
    flags (e.g. `--accept-eula`, `--base-model`, `--model-package-group`,
    staging explanation)
- Validation returns structured diagnostics so tests can assert field, value,
  hints, and redaction directly; preview shows warnings/ignored-argument notes.

### 5. Testing strategy

No test may replace `SFTTrainer`, `ModelTrainer`, `Session`, or top-level SDK
resource classes with hand-written stand-ins. Tests split into:

1. **Pure unit tests**
   - settings, backend constraints, sequence bucket, job naming, dataset
     export/hash, preview rendering, diagnostics formatting/redaction.
2. **SDK contract tests with botocore boundary stubs**
   - Inject real `boto3` clients wrapped by botocore `Stubber` (or a thin
     test session factory returning them) into real SDK `Session`/resource
     calls; mock HTTP only for external Hugging Face APIs.
   - Construct real `SFTTrainer`, `ModelTrainer`, `TrainingJob`,
     `ModelPackageGroup`/config objects so required-parameter validation,
     model-resolution behavior, request serialization, and errors are actually
     exercised.
   - Assert on captured serialized requests: compute/Spot fields for
     `model-trainer`, no Spot fields for managed SFT, EULA flag, model package
     config, stopping conditions, datasets/URIs, role, tags, etc.
   - Preflight STS/S3/role validation tests use real boto3 clients + `Stubber`
     rather than fake `FakeSession`/`FakeS3` classes.
   - Job monitoring tests use real `TrainingJob` resource with stubbed
     `describe_training_job` responses.
3. **Opt-in local container test**
   - Marked/skipped unless explicitly enabled (e.g. env var) and Docker is
     available.
   - Exercises the custom remote `entrypoint.py` through
     `ModelTrainer(training_mode=Mode.LOCAL_CONTAINER)` with local fixtures
     (small model/tokenizer/dataset; no AWS access), validating custom
     hyperparameters, completion-only behavior, checkpoint/output paths as
     feasible. Release/dev smoke, not part of default unit run.
4. **Opt-in live AWS dry-run smoke test**
   - Skipped unless opt-in env/config provided; uses real AWS credentials,
     region, role, bucket, and a configurable supported Hub model for managed
     SFT.
   - Calls real default session and `SFTTrainer.train(dry_run=True)` plus
     `ModelTrainer.train(dry_run=True)` where applicable (against an existing
     S3 dataset fixture) to detect provider/SDK contract drift before paid runs.
   - Asserts no training job is submitted and never prints secrets.

### 6. Python version alignment

- Change `.python-version` to `3.12`.
- Change `pyproject.toml` `requires-python` to `>=3.12,<3.13` (newest
  SageMaker SDK v3 documented support range is 3.10–3.12).
- Keep `sagemaker>=3` unpinned; do not add a tested-version pin per user
  preference.
- Re-lock and sync with uv under Python 3.12; ensure `botocore[crt]` / `awscrt`
  installs and the full test suite runs under 3.12.
- Update readme/setup docs where Python 3.14 or old backend limitations are
  documented.

## User decisions captured

- Keep `model-trainer` as the custom Spot/arbitrary-HF/HF-upload/GGUF path.
- Rewrite `sft-trainer` to the documented managed path; drop monkeypatch and
  custom provider wrappers.
- Managed SFT does not retain Spot or arbitrary-HF guarantees; tradeoff is
  explicit.
- Validate each argument and add richer diagnostics for user fixability.
- Use real SDK objects + botocore boundary mocks, local-container smoke, and
  opt-in live dry-run smoke.
- Do not pin `sagemaker`; downgrade Python to a supported version instead.
- Do not prescribe a fixed base model; allow other base models (e.g. a Qwen
  model), with backend-appropriate validation.

## What is left to the builder

- Exact module/function decomposition and CLI flag names (semantics above are
  fixed).
- Diagnostic data class shape and rich rendering layout.
- Botocore `Stubber` harness/session factory and fixtures for real SDK object
  tests, including any minimal refactoring needed to inject sessions/clients.
- Local-container opt-in test fixture details and live smoke test configuration
  naming.
- Rewriting/deleting existing fake-based tests to match the new contract,
  keeping all unrelated tests green on Python 3.12.
