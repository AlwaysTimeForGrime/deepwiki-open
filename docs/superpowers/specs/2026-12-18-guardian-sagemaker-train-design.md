# Guardian SageMaker Spot Training CLI — Design

_Date: 2026-12-18_

## Intent

Add `guardian-eval train` as a first-class CLI command beside `export-sft` and
`ui`, turning the existing Guardian workflow into:

`export-sft (train split) -> SageMaker Spot SFT -> HF artifacts -> guardian-eval`

The command must be safe to run from a laptop by default: every submission is
Spot-only, has a 30-minute default hard runtime limit, shows the exact AWS
payload before submission, and requires explicit confirmation before any
billable job is created.

## Goals

- `guardian-eval train` submits SageMaker training jobs using `sagemaker>=3`
  (v3 APIs only, never removed v2 `HuggingFace` Estimator APIs).
- Reuse `guardian.export.export_training_dataset()` so training data comes
  exclusively from the dataset `train` split and retains deterministic,
  label-balanced subsets, reason-before-decision targets, and invalid-row
  skipping.
- Adopt both v3 training paths behind `--backend`:
  - `model-trainer` (default): `sagemaker.train.ModelTrainer` + custom
    `entrypoint.py` in an isolated remote payload; supports completion-only
    loss masking, checkpoint resume, HF upload, and optional GGUF export.
  - `sft-trainer`: `sagemaker.train.SFTTrainer` managed SFT path using the same
    exported JSONL training input and SageMaker model package output.
- Enforce **Spot-only**. No on-demand setting or fallback toggle is exposed.
- Enforce a configurable hard runtime limit via SageMaker
  `StoppingCondition`; default `--max-run 1800` seconds (30 minutes).
- Before submission, display all values sent to AWS, mask secrets, print a
  bold red shout banner with the exact warning text, and default the
  confirmation prompt to No. `--yes` skips the prompt but still prints the
  preview and banner.
- Keep `sagemaker>=3` and `optimum>=2.3.1` in `guardian/pyproject.toml`; do not
  remove or narrow existing dependencies. Add explicit `boto3` with
  `uv add --project guardian boto3` only if needed.

## Non-goals

- No on-demand instances, no serverless training, no HyperPod.
- No `train-status` / `train-logs` subcommands in this increment (optional
  helpers from the original sketch remain future work).
- No changes to evaluation, export-sft behavior, dashboard, or existing
  `GuardianSettings` defaults.
- SFTTrainer artifacts stay in SageMaker Model Registry in this increment; it
  does not publish to HF or export GGUF. `--export-gguf` with
  `--backend sft-trainer` is rejected before submission.
- Do not commit or push; leave work uncommitted.

## Cost-control design

- **Spot only:** Both backend builders always pass
  `Compute(..., enable_managed_spot_training=True)` and never leave
  `compute=None`. Tests assert the flag is `True` in both backend builders.
- **Hard runtime cap:** `--max-run SECONDS` defaults to `1800` (30m); mapped to
  `StoppingCondition(max_runtime_in_seconds=settings.max_run, ...)`. Values
  must be positive.
- **Spot wait cap:** `--max-wait SECONDS` defaults to `max_run + 1800`
  (60m with defaults) and must be strictly greater than `max_run` so managed
  Spot has time to provision/recover without leaving wait unbounded.
- **Bounded data work by default:** `--max-rows` defaults to `5000`
  (deterministic balanced subset via `export_training_dataset`; `0` means all
  rows and emits a preview warning because it will likely exceed the 30m cap).
  `--seed` defaults to `2026`.
- **No mutation before confirmation:** dataset export, plan construction, and
  read-only preflight happen before confirmation. HF repo creation, S3 upload,
  and SageMaker job creation happen only after the user confirms or passes
  `--yes`. `--dry-run` prints the preview and banner and exits without any
  write/submit calls.
- **Payload transparency:** `render_training_preview()` prints backend, region,
  role ARN, instance type/count, Spot flag, max run/wait, base model, dataset
  split/rows/seed/hash, S3 input/output/checkpoint URIs, HF output repo,
  hyperparameters, environment, source/image info, and warnings. Secret values
  render as `<redacted>`; tests assert the token value never appears in output.
- **Exact confirmation warning:** constant
  `AWS_PREVIEW_BANNER = "HERE IS WHAT IS BEING SENT TO AWS FOR INFERENCE, MAKE SURE YOU DOUBLE CHECK BEFORE HITTING YES"`
  is rendered in a bold red panel before the prompt.
- **Confirmation:** `typer.confirm("Submit this SageMaker training job to AWS?", default=False)`.
  Declining prints "Guardian training cancelled." and exits 0 without AWS
  writes. `--no-input` without `--yes` exits with an error. `--yes` still
  prints the preview and banner.
- **Post-run reporting:** wait loop reports SageMaker status, billable seconds,
  training seconds, and failure reason; actual USD is not guessed because Spot
  prices vary (billable seconds are what AWS charges against the hard limit).

## v3 API choices verified against installed sagemaker 3.33.0

- Use `sagemaker.train.ModelTrainer` and `sagemaker.train.SFTTrainer`.
- Config imports use non-deprecated paths:
  `sagemaker.core.training.configs` (`SourceCode`, `Compute`, `InputData`) and
  `sagemaker.core.shapes` (`StoppingCondition`, `CheckpointConfig`,
  `OutputDataConfig`). `sagemaker.train.configs` is a deprecation shim.
- `ModelTrainer.train(wait=False, logs=False, dry_run=..., on_submit=...)`
  returns/submits a `TrainingJob`; capture job name via `on_submit`/return.
- `SFTTrainer.train(training_dataset=..., wait=False, dry_run=..., on_submit=...)`
  has no `logs` argument; use `wait=False` and our own monitor.
- `SourceCode.requirements` is the path _within_ `source_dir` to
  `requirements.txt`.
- Hugging Face DLC image resolution:
  `image_uris.retrieve(framework="huggingface", region=region, version="5.3.0", py_version="py312", instance_type=instance_type, image_scope="training", base_framework_version="pytorch2.9.0")`.

## CLI surface

`guardian-eval train` options (defaults from `TrainingSettings`, overridable by
`GUARDIAN_*` env vars and `.env`):

- `--backend` `model-trainer|sft-trainer`, default `model-trainer`
- `--base-model` default `Janat96/guardian-qwen-latin`
- `--dataset` default `Janat96/guardian-dataset-english`
- `--output-repo` default `Janat96/guardian-qwen-latin-sft`
- `--epochs` default `1`, `--lr` default `2e-5`, `--batch-size` default `4`
- `--max-seq-length` default `1536`
- `--completion-only/--no-completion-only` default `True`
- `--max-rows` default `5000`, `--seed` default `2026`
- `--instance-type` default `ml.g5.xlarge`
- `--role-arn` (env `GUARDIAN_SAGEMAKER_ROLE_ARN`)
- `--region`
- `--max-run` seconds default `1800`, `--max-wait` seconds default `max_run + 1800`
- `--s3-bucket`, `--s3-prefix` default `guardian/training`
- `--wait/--no-wait` default `True`
- `--export-gguf/--no-export-gguf` default `False`, `--quant` default `Q4_K_M`
- `--model-package-group` default `guardian-sft-models`
- `--yes/-y`, `--no-input`, `--dry-run`, `-h/--help`

## Module layout

All under the existing `guardian/src/guardian/` package and uv project:

- `training/config.py`: enums, constants, `TrainingSettings` (env prefix
  `GUARDIAN_`, `.env`, `HF_TOKEN` alias), `merge_training_settings`,
  `sequence_length_bucket`, `make_job_name`, `validate_backend_constraints`,
  `resolve_hf_token`.
- `training/preflight.py`: `AwsIdentity`, `resolve_aws_identity` (STS, region,
  role ARN format, bucket default `sagemaker-{region}-{account}`, read-only
  `head_bucket`), `validate_sagemaker_role` (SDK `resolve_and_validate_role`
  read-only trust/required-permission validation), `validate_hf_access` (`whoami`, base model/dataset info,
  write-role check), `ensure_output_repo`, `upload_dataset`.
- `training/dataset.py`: `PreparedDataset`, `prepare_training_dataset`
  (always split `train`, messages format; sha256).
- `training/plan.py`: `TrainingPlan`, `TrainingPreview`, `S3Locations`,
  `build_s3_locations`, `build_training_plan`, `resolve_training_image`.
- `ui.py` additions: `render_training_preview`,
  `render_training_confirmation_banner`, `render_job_link`,
  `render_training_summary`.
- `training/model_trainer.py`: custom backend config builders, `ModelTrainer`
  builder/submit, `remote_source_dir`.
- `training/sft_trainer.py`: SFTTrainer backend builder/submit and validation.
- `training/monitor.py`: `JobOutcome`, `console_job_url`, `describe_job`,
  `wait_for_job`, optional CloudWatch log streaming.
- `training/remote/entrypoint.py`: self-contained container script; lazy heavy
  imports; argparse hyperparameters; completion-only encode/mask; vocab-size
  assertion; checkpoint resume; HF safetensors upload before GGUF conversion;
  pinned llama.cpp conversion/quantization + legacy `</s>` metadata fix.
- `training/remote/requirements.txt`: pinned
  `transformers==5.27.1`, `datasets==5.2.0`, `accelerate==1.16.0`,
  `huggingface-hub==2.8.0`, `safetensors==0.8.0`, `gguf==0.19.0`.
- `training/remote/llama_cpp_commit.txt`: `2af3213395dbb57d926a39caea6b22fbde484e5c`.
- `cli.py`: `train` command wiring using existing Rich/Typer patterns.

## Backend contracts

### Custom `model-trainer`

- Input JSONL uploaded after confirmation to
  `s3://{bucket}/{prefix}/{job}/datasets/train.jsonl`.
- `ModelTrainer` receives `SourceCode(source_dir=remote_source_dir(),
  entry_script="entrypoint.py", requirements="requirements.txt")`,
  `Compute(instance_type=..., instance_count=1, volume_size_in_gb=30,
  enable_managed_spot_training=True)`,
  `StoppingCondition(max_runtime_in_seconds=max_run,
  max_wait_time_in_seconds=max_wait)`,
  `CheckpointConfig(s3_uri=..., local_path="/opt/ml/checkpoints")`,
  `OutputDataConfig(s3_output_path=...)`,
  `InputData(channel_name="train", data_source=... )`,
  `hyperparameters` with model/output/epochs/lr/batch/seq/completion/gguf/quant/seed,
  and `environment={"HF_TOKEN": token, ...}`.
- Entrypoint validates `len(tokenizer) == model.config.vocab_size`; supports
  completion-only label masking; checkpoints periodically and resumes; saves
  `/opt/ml/model`; uploads safetensors to `--output-repo` before optional GGUF
  conversion; if `--export-gguf`, runs pinned llama.cpp conversion to f16 then
  quantize, fixes `</s>` special-token metadata, uploads GGUF, and CLI prints
  `uv run --project guardian guardian-eval --model-repo {output_repo}:{quant}`.

### Managed `sft-trainer`

- Uses same exported JSONL S3 input; constructor:
  `SFTTrainer(model=base_model, training_type=TrainingType.FULL,
  model_package_group=..., compute=Compute(..., enable_managed_spot_training=True),
  training_dataset=uri, s3_output_path=..., stopping_condition=...,
  sequence_length=sequence_length_bucket(max_seq_length), ...)`.
- Never passes `validation_dataset` (official validation split stays untouched).
- Constructor/submit failure due to unsupported model/recipe is surfaced as a
  clear error before any job is created. Artifacts are reported as SageMaker
  model package ARN; HF/GGUF export is not part of this backend.

## v3 Feature Checklist

The migration guide checklist is recorded here with explicit scope decisions:

| Feature | Decision |
| --- | --- |
| Resource chaining (`ModelTrainer` → `TrainingJob` → `ModelBuilder`) | Train job/TrainingJob capture is in scope; `ModelBuilder` deployment is deferred (Guardian evaluates GGUF via `llama-server`, not SageMaker endpoints). |
| Local mode (`Mode.LOCAL_CONTAINER`) | Deferred; requires Docker and does not exercise Spot/AWS cost controls. |
| Distributed (`sagemaker.train.distributed.Distributed`) | Deferred; 0.5B model fits single `ml.g5.xlarge`. |
| Custom Docker images (`ModelTrainer(training_image=...)`) | Explicit `training_image` is in scope via pinned Hugging Face DLC URI. |
| Attaching jobs (`trainer.latest_training_job = TrainingJob.get(job_name)`) | Deferred to future `train-status`/`train-logs` helpers; monitor uses boto3 `describe_training_job` by job name. |
| Local mode / processing / pipelines via `sagemaker.mlops` | Deferred; single training job orchestrated directly by CLI. |
| Migration mappings (`fit`→`train`, `TrainingInput`→`InputData`, `output_path`→`OutputDataConfig`, `train_instance_type`→`Compute`) | In scope; all v3 code uses `ModelTrainer`/`SFTTrainer` with structured config objects. |
