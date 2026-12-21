# Guardian SageMaker Spot Training CLI Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a cost-controlled `guardian-eval train` CLI that exports train-split JSONL, previews the exact AWS payload, confirms explicitly, and runs either a custom `ModelTrainer` Spot job or a managed `SFTTrainer` Spot job with a 30-minute default hard runtime limit.

**Architecture:** New `guardian.training` package handles config, dataset export reuse, read-only preflight, plan/preview, both v3 SageMaker backends, monitoring, and the isolated remote container payload. `cli.py` wires `guardian-eval train`; `ui.py` owns all Rich preview/banner/summary rendering.

**Tech Stack:** Python 3.14 local uv project (`cerberus-guardian`), Typer/Rich/Pydantic Settings, `sagemaker>=3` v3 APIs, `boto3`, `datasets`, `huggingface_hub`, pytest. Remote container: Python 3.12 Hugging Face DLC, `transformers`, `datasets`, `accelerate`, `safetensors`, `huggingface-hub`, `gguf`, pinned `llama.cpp`.

**Spec:** `docs/superpowers/specs/2026-12-18-guardian-sagemaker-train-design.md`

## Global Constraints

- **Spot only:** every backend always sets `Compute(..., enable_managed_spot_training=True)`; no `--no-spot`, no `compute=None`, no on-demand fallback.
- **Default 30-minute run limit:** `--max-run` default `1800` seconds; `--max-wait` default `max_run + 1800`; require `max_wait > max_run`.
- **Exact confirmation banner:** `AWS_PREVIEW_BANNER = "HERE IS WHAT IS BEING SENT TO AWS FOR INFERENCE, MAKE SURE YOU DOUBLE CHECK BEFORE HITTING YES"` in bold red before confirmation.
- **No writes before confirmation:** no HF repo creation, S3 upload, or job creation before yes; `--dry-run` exits without writes.
- **Keep dependencies:** do not remove `sagemaker>=3` or `optimum>=2.3.1` or narrow SageMaker’s dependency pull. Add `boto3` explicitly via `uv add --project guardian boto3` if imported directly.
- **uv project conventions:** run with `uv run --project guardian ...`; update `guardian/pyproject.toml` + `guardian/uv.lock` only through uv commands; no root workspace changes.
- **Data:** training data always comes from the `train` split via `guardian.export.export_training_dataset()`; never export the `validation` split.
- **Tests:** all unit tests offline (mock boto3/HfApi/MageMaker SDK); run `uv run --project guardian -m pytest guardian/tests -q`. Pylint errors-only must stay clean.
- **No commits/pushes:** leave all work uncommitted per user instruction.
- **Do not change** evaluation, `export-sft`, dashboard behavior, or existing `GuardianSettings` defaults.

## Review Focus

- **Secret leakage:** HF token must never appear in preview output, logs, or serialized preview JSON; assert `<redacted>` and absence of raw token.
- **Decline / non-interactive path:** answering No, or using `--no-input` without `--yes`, must leave AWS/HF write mocks uncalled.
- **Spot and limit bypass:** both backend builders must be asserted to produce `enable_managed_spot_training is True` and matching stopping conditions; settings must reject `max_wait <= max_run`.
- **Validation split contamination:** dataset preparation must call `load_training_dataset(dataset, "train")` and `export_training_dataset(..., split="train")`; test asserts validation is never loaded.
- **SFT backend unsupported options:** `--backend sft-trainer --export-gguf` must fail before preflight/submission; `SFTTrainer` must be called with Spot `Compute`, `TrainingType.FULL`, stopping condition, and no `validation_dataset`.

---

### Task 1: Training config, settings, and naming helpers

**Files:**

- Create: `guardian/src/guardian/training/__init__.py`
- Create: `guardian/src/guardian/training/config.py`
- Create: `guardian/tests/test_training_config.py`

**Interfaces:**

- Consumes: `pydantic`, `pydantic_settings`, existing `.env` conventions.
- Produces:
  - `class TrainingBackend(str, Enum)`: `MODEL_TRAINER = "model-trainer"`, `SFT_TRAINER = "sft-trainer"`
  - Constants: `AWS_PREVIEW_BANNER`, `DEFAULT_MAX_RUN_SECONDS = 1800`, `DEFAULT_MAX_WAIT_PADDING_SECONDS = 1800`, `DEFAULT_MAX_ROWS = 5000`, `DEFAULT_SEED = 2026`, `DEFAULT_MAX_SEQ_LENGTH = 1536`, `DEFAULT_INSTANCE_TYPE = "ml.g5.xlarge"`, `DEFAULT_QUANT = "Q4_K_M"`, `SUPPORTED_QUANTS = ("Q4_0", "Q4_K_M", "Q5_K_M", "Q8_0")`.
  - `class TrainingSettings(BaseSettings)` with `model_config = SettingsConfigDict(env_prefix="GUARDIAN_", env_file=".env", extra="ignore")` and fields/defaults from spec. `hf_token: SecretStr | None = Field(default=None, validation_alias=AliasChoices("HF_TOKEN", "GUARDIAN_HF_TOKEN"))`; CLI-only settings not stored. `model_validator(mode="after")`: resolve `max_wait = max_run + DEFAULT_MAX_WAIT_PADDING_SECONDS` when None; reject `max_wait <= max_run`; reject `output_repo == base_model`; reject `max_seq_length < 128`; reject unknown `quant` when `export_gguf` is True. Field `sagemaker_role_arn: str = ""`.
  - `merge_training_settings(base: TrainingSettings, overrides: Mapping[str, object | None]) -> TrainingSettings`
  - `sequence_length_bucket(max_seq_length: int) -> str` returning smallest of `("1K","2K","4K","8K","16K","32K","64K","128K")` that is `>= max_seq_length` (raise `ValueError` above `131072`).
  - `make_job_name(backend: TrainingBackend, *, now: datetime | None = None, suffix: str | None = None) -> str` returning `guardian-{backend.value}-{YYYYMMDD-HHMMSS}-{6 hex}` (test injects `now`/`suffix`), restricted to alphanumeric and hyphen characters and max 63 chars.
  - `validate_backend_constraints(settings: TrainingSettings) -> None` raising `ValueError` when `backend is TrainingBackend.SFT_TRAINER and export_gguf`.
  - `resolve_hf_token(settings: TrainingSettings) -> str` returning token value or raising `ValueError("HF_TOKEN is required...")`.

- [ ] **Step 1: Write failing tests** in `guardian/tests/test_training_config.py`:

```python
def test_training_defaults_are_cost_controlled():
    settings = TrainingSettings(_env_file=None)
    assert settings.backend is TrainingBackend.MODEL_TRAINER
    assert settings.max_run == 1800
    assert settings.max_wait == 3600
    assert settings.max_rows == 5000
    assert settings.max_seq_length == 1536
    assert settings.instance_type == "ml.g5.xlarge"
    assert settings.output_repo == "Janat96/guardian-qwen-latin-sft"
    assert settings.base_model == "Janat96/guardian-qwen-latin"
    assert settings.export_gguf is False
    assert settings.quant == "Q4_K_M"

def test_training_env_and_override(monkeypatch):
    monkeypatch.setenv("GUARDIAN_MAX_RUN", "600")
    monkeypatch.setenv("GUARDIAN_SAGEMAKER_ROLE_ARN", "arn:aws:iam::123:role/SageMakerRole")
    monkeypatch.setenv("HF_TOKEN", "hf_secret")
    base = TrainingSettings(_env_file=None)
    merged = merge_training_settings(base, {"epochs": 2, "max_rows": None})
    assert base.max_run == 600
    assert base.max_wait == 2400
    assert base.sagemaker_role_arn.endswith("SageMakerRole")
    assert resolve_hf_token(base) == "hf_secret"
    assert merged.epochs == 2
    assert merged.max_rows == 5000

def test_invalid_max_wait_and_self_overwrite_rejected():
    with pytest.raises(ValidationError):
        TrainingSettings(_env_file=None, max_run=1800, max_wait=1800)
    with pytest.raises(ValidationError):
        TrainingSettings(_env_file=None, base_model="a/b", output_repo="a/b")

def test_job_name_and_buckets():
    name = make_job_name(TrainingBackend.MODEL_TRAINER, now=datetime(2026, 12, 18, 1, 2, 3), suffix="abc123")
    assert name == "guardian-model-trainer-20261218-010203-abc123"
    assert len(name) <= 63
    assert sequence_length_bucket(1536) == "2K"
    assert sequence_length_bucket(1024) == "1K"

def test_sft_backend_rejects_gguf():
    settings = TrainingSettings(_env_file=None, backend=TrainingBackend.SFT_TRAINER, export_gguf=True)
    with pytest.raises(ValueError, match="export-gguf"):
        validate_backend_constraints(settings)
```

- [ ] **Step 2: Run tests to verify failure**

Run: `uv run --project guardian -m pytest guardian/tests/test_training_config.py -q`
Expected: FAIL (module/import missing).

- [ ] **Step 3: Implement** `guardian/src/guardian/training/__init__.py` (docstring only) and `config.py` per Interfaces. Use Pydantic `SecretStr`; derive default `max_wait` in `model_validator(mode="after")` and reassign `self.max_wait`; set `hf_token` alias with `AliasChoices`; allow `populate_by_name=True` so tests can pass `hf_token=` if needed.

- [ ] **Step 4: Run tests to verify pass**

Run: `uv run --project guardian -m pytest guardian/tests/test_training_config.py -q`
Expected: all pass.

---

### Task 2: Preflight, S3 uploads, and HF access helpers

**Files:**

- Create: `guardian/src/guardian/training/preflight.py`
- Create: `guardian/tests/test_training_preflight.py`

**Interfaces:**

- Consumes: `TrainingSettings`, `resolve_hf_token` from Task 1; `boto3`, `botocore.exceptions.ClientError`, `huggingface_hub.HfApi`.
- Produces:
  - `@dataclass(frozen=True) class AwsIdentity: account_id: str; region: str; caller_arn: str; bucket: str`
  - `resolve_aws_identity(settings: TrainingSettings, session: boto3.Session | None = None) -> AwsIdentity`: create `boto3.Session(region_name=settings.region)`; require region; validate `sagemaker_role_arn` starts `arn:` and contains `:role/` (raise `ValueError`); call `sts.get_caller_identity()`; derive bucket `settings.s3_bucket or f"sagemaker-{region}-{account_id}"`; call `s3.head_bucket(Bucket=bucket)` and raise `ValueError` mentioning `--s3-bucket` / `aws s3 mb` on 404/403.
  - `validate_hf_access(settings: TrainingSettings, token: str) -> None`: `HfApi(token=token)`; `whoami()`; reject read-only role; `model_info(settings.base_model)`; `dataset_info(settings.dataset)`; map HF errors to `ValueError` with repo names.
  - `ensure_output_repo(settings: TrainingSettings, token: str) -> None`: `HfApi(token=token).create_repo(settings.output_repo, repo_type="model", exist_ok=True)`.
  - `upload_dataset(aws: AwsIdentity, dataset_uri: str, local_path: Path, session: boto3.Session | None = None) -> None`: parse `s3://bucket/key`; `upload_file(str(local_path), bucket, key)` using session client.
- **Never** call `ensure_output_repo`, `upload_dataset`, or any write helper during preflight/planning.

- [ ] **Step 1: Write failing tests** in `guardian/tests/test_training_preflight.py` using fake clients/HfApi classes and `monkeypatch`:

```python
def test_resolve_aws_identity_derives_bucket(monkeypatch):
    fake_sts = FakeSts(account="123456789012")
    fake_s3 = FakeS3(bucket_ok=True)
    fake_session = FakeSession(region="us-east-1", clients={"sts": fake_sts, "s3": fake_s3})
    settings = TrainingSettings(_env_file=None, sagemaker_role_arn="arn:aws:iam::123456789012:role/SageMakerRole")
    ident = resolve_aws_identity(settings, session=fake_session)
    assert ident.account_id == "123456789012"
    assert ident.bucket == "sagemaker-us-east-1-123456789012"
    assert fake_s3.head_calls == ["sagemaker-us-east-1-123456789012"]

def test_resolve_aws_identity_requires_role_and_bucket():
    with pytest.raises(ValueError, match="role"):
        resolve_aws_identity(TrainingSettings(_env_file=None), session=fake_session)

def test_validate_hf_access_checks_base_dataset_and_write(monkeypatch):
    ... # fake HfApi records whoami/model_info/dataset_info; assert all called; read-only role raises
```

Also test `ensure_output_repo` calls `create_repo(... exist_ok=True)`, `upload_dataset` splits bucket/key and calls `upload_file`, and preflight functions do not create jobs.

- [ ] **Step 2: Run failing tests**

Run: `uv run --project guardian -m pytest guardian/tests/test_training_preflight.py -q`
Expected: FAIL.

- [ ] **Step 3: Implement** `preflight.py` with injectable `session` parameters and module-level `boto3`/`HfApi` references for monkeypatching. Keep imports of `boto3`/`HfApi` at module level; no network at import time.

- [ ] **Step 4: Run passing tests**

Run: `uv run --project guardian -m pytest guardian/tests/test_training_preflight.py -q`
Expected: all pass.

---

### Task 3: Dataset preparation, plan, preview model, and UI rendering

**Files:**

- Create: `guardian/src/guardian/training/dataset.py`
- Create: `guardian/src/guardian/training/plan.py`
- Modify: `guardian/src/guardian/ui.py`
- Create: `guardian/tests/test_training_plan.py`
- Modify: `guardian/tests/test_ui.py`

**Interfaces:**

- Consumes: `export_training_dataset`, `ExportFormat`, `ExportStats`, `load_training_dataset` from `guardian.export`; `AwsIdentity` from Task 2; `TrainingSettings`, `TrainingBackend`, `make_job_name` from Task 1; `image_uris.retrieve`.
- Produces:
  - `dataset.py`: `@dataclass(frozen=True) class PreparedDataset: path: Path; stats: ExportStats; sha256: str`; `prepare_training_dataset(settings: TrainingSettings, work_dir: Path) -> PreparedDataset`: call `load_training_dataset(settings.dataset, "train")`, then `export_training_dataset(loaded, output=work_dir / "train.jsonl", fmt=ExportFormat.MESSAGES, split="train", max_rows=settings.max_rows, seed=settings.seed)`; compute sha256 over bytes. (No split option on settings.)
  - `plan.py`:
    - `@dataclass(frozen=True) class S3Locations: bucket: str; prefix: str; training_data_uri: str; output_s3_uri: str; checkpoint_s3_uri: str`
    - `build_s3_locations(aws: AwsIdentity, settings: TrainingSettings, job_name: str) -> S3Locations` producing `s3://{bucket}/{prefix}/{job_name}/datasets/train.jsonl`, `.../output`, `.../checkpoints`.
    - `@dataclass(frozen=True) class TrainingPreview` fields matching spec payload: `backend`, `job_name`, `region`, `role_arn`, `instance_type`, `instance_count`, `spot`, `max_run_seconds`, `max_wait_seconds`, `base_model`, `dataset`, `dataset_rows`, `approve_count`, `deny_count`, `dataset_sha256`, `training_data_uri`, `output_s3_uri`, `checkpoint_s3_uri`, `output_repo`, `export_gguf`, `quant`, `hyperparameters: Mapping[str, str]`, `environment: Mapping[str, str]`, `training_image: str | None`, `source_files: tuple[str, ...]`, `model_package_group`, `warnings: tuple[str, ...]`; method `to_dict() -> dict[str, object]`.
    - `resolve_training_image(region: str, instance_type: str) -> str` calling `image_uris.retrieve(framework="huggingface", region=region, version="5.3.0", py_version="py312", instance_type=instance_type, image_scope="training", base_framework_version="pytorch2.9.0")`.
    - `build_training_preview(settings, aws, job_name, dataset, locations, training_image) -> TrainingPreview`: sets `spot=True`; `environment={"HF_TOKEN": "<redacted>"}`; hyperparameters keys `model_id`, `output_repo`, `epochs`, `learning_rate`, `batch_size`, `max_seq_length`, `completion_only`, `export_gguf`, `quant`, `seed` as strings; warnings include all-rows warning when `max_rows == 0`, SFT backend HF/GGUF limitation when `backend is SFT_TRAINER`, and export-gguf overhead warning when enabled.
    - `@dataclass(frozen=True) class TrainingPlan: settings; aws; job_name; dataset: PreparedDataset; locations: S3Locations; training_image: str | None; source_dir: Path | None; preview: TrainingPreview`
    - `build_training_plan(settings, aws, work_dir) -> TrainingPlan`: prepare dataset, make job name, locations, resolve image and set `source_dir = Path(__file__).parent / "remote"` only for `MODEL_TRAINER` (no import from `model_trainer`; keeps task order independent), build preview.
  - `ui.py` additions:
    - `render_training_preview(console: Console, preview: TrainingPreview) -> None`: Rich table titled `SageMaker training submission preview`; includes all fields, renders `spot` as `True (enforced)`, humanizes runtime `30m (1,800s)`, masks environment (value already redacted), prints warnings.
    - `render_training_confirmation_banner(console: Console) -> None`: bold red `Panel(AWS_PREVIEW_BANNER, border_style="bold red", style="bold red")`.
  - Tests:
    - dataset: monkeypatch `load_training_dataset` and `export_training_dataset`; assert `load_training_dataset` called with `(dataset, "train")`; export called with `split="train"`, `fmt=ExportFormat.MESSAGES`, `max_rows`, `seed`; sha256 deterministic; invalid/validation not called.
    - plan: `build_s3_locations` exact URIs; `build_training_preview` has `spot is True`, env redacted, warnings; `resolve_training_image` monkeypatch `image_uris.retrieve` and assert args include version/py_version/base_framework_version.
    - UI: `render_training_preview` output includes "Spot", "True (enforced)", "30m (1,800s)", S3 URIs, hyperparameters, warnings, and does not contain a raw token; `render_training_confirmation_banner` output contains exact `AWS_PREVIEW_BANNER` phrase.

- [ ] **Step 1: Write failing tests** for dataset/plan/UI with these assertions.
- [ ] **Step 2: Run failing tests**

Run: `uv run --project guardian -m pytest guardian/tests/test_training_plan.py guardian/tests/test_ui.py -q`
Expected: FAIL.

- [ ] **Step 3: Implement** `dataset.py`, `plan.py`, and UI additions. Keep `TrainingPreview` independent of boto3 to remain easy to test.
- [ ] **Step 4: Run passing tests**

Run: `uv run --project guardian -m pytest guardian/tests/test_training_plan.py guardian/tests/test_ui.py -q`
Expected: all pass.

---

### Task 4: Custom `ModelTrainer` backend

**Files:**

- Create: `guardian/src/guardian/training/model_trainer.py`
- Create: `guardian/tests/test_training_model_trainer.py`

**Interfaces:**

- Consumes: `TrainingPlan`, `TrainingSettings`; SageMaker v3 imports at module level for monkeypatching:
  `from sagemaker.train import ModelTrainer`; `from sagemaker.core.training.configs import Compute, InputData, SourceCode`; `from sagemaker.core.shapes import CheckpointConfig, OutputDataConfig, StoppingCondition`; `from sagemaker.core.helper.session_helper import Session`.
- Produces:
  - `remote_source_dir() -> Path`: `Path(__file__).parent / "remote"`.
  - `build_compute(settings) -> Compute`: always `Compute(instance_type=settings.instance_type, instance_count=1, volume_size_in_gb=30, enable_managed_spot_training=True)`.
  - `build_stopping_condition(settings) -> StoppingCondition`: always `StoppingCondition(max_runtime_in_seconds=settings.max_run, max_wait_time_in_seconds=settings.max_wait)`.
  - `build_hyperparameters(plan) -> dict[str, str]`: `model_id`, `output_repo`, `epochs`, `learning_rate`, `batch_size`, `max_seq_length`, `completion_only` (`"true"`/`"false"`), `export_gguf`, `quant`, `seed`.
  - `build_model_trainer(plan: TrainingPlan, hf_token: str) -> ModelTrainer`: constructs `ModelTrainer` with `sagemaker_session=Session(boto_session=boto3.Session(region_name=plan.aws.region))`, `role=settings.sagemaker_role_arn`, `base_job_name=plan.job_name`, `training_image=plan.training_image`, `source_code=SourceCode(source_dir=str(remote_source_dir()), entry_script="entrypoint.py", requirements="requirements.txt")`, `compute=build_compute(settings)`, `stopping_condition=build_stopping_condition(settings)`, `checkpoint_config=CheckpointConfig(s3_uri=plan.locations.checkpoint_s3_uri, local_path="/opt/ml/checkpoints")`, `output_data_config=OutputDataConfig(s3_output_path=plan.locations.output_s3_uri)`, `input_data_config=[InputData(channel_name="train", data_source=plan.locations.training_data_uri)]`, `hyperparameters=build_hyperparameters(plan)`, `environment={"HF_TOKEN": hf_token, "HF_HUB_DISABLE_TELEMETRY": "1"}`.
  - `submit_model_trainer(plan, hf_token, *, dry_run: bool = False) -> str`: create trainer; call `train(wait=False, logs=False, dry_run=dry_run, on_submit=capture)` where capture stores `getattr(job, "training_job_name", plan.job_name)`; return captured name (or `plan.job_name` when `dry_run=True` returns None).
- Tests:
  - `build_compute` result has `enable_managed_spot_training is True`, `instance_type == "ml.g5.xlarge"`, `instance_count == 1`; `build_stopping_condition` has `max_runtime_in_seconds == 1800`, `max_wait_time_in_seconds == 3600` with defaults and custom `max_run=600` -> `2400`.
  - `build_hyperparameters` exact keys/string values, `completion_only` "true"/"false".
  - `test_build_model_trainer_always_spot`: monkeypatch `guardian.training.model_trainer.ModelTrainer`, `Session` to fakes; assert kwargs contain compute with spot true, checkpoint config, input channel train, source requirements/entrypoint, environment token; no `validation` channel.
  - `test_submit_model_trainer_dry_run_does_not_wait`: fake trainer records `train` kwargs; assert `wait is False`, `logs is False`, `dry_run is True`; for dry_run False fake `train` calls `on_submit(FakeJob("job-123"))` and returns `"job-123"`.

- [ ] **Step 1: Write failing tests** with fake classes/monkeypatch.
- [ ] **Step 2: Run failing tests**

Run: `uv run --project guardian -m pytest guardian/tests/test_training_model_trainer.py -q`
Expected: FAIL.

- [ ] **Step 3: Implement** `model_trainer.py`; ensure `remote/source_dir` check helper raises if missing (test creates monkeypatch or uses actual remote files after Task 6? For Task 4 test create dummy expected files? Avoid dependency: `remote_source_dir()` just returns path; test doesn't require files existing; later Task 6 adds them; or create minimal files now? Keep path.)
- [ ] **Step 4: Run passing tests**

Run: `uv run --project guardian -m pytest guardian/tests/test_training_model_trainer.py -q`
Expected: all pass.

---

### Task 5: Managed `SFTTrainer` backend

**Files:**

- Create: `guardian/src/guardian/training/sft_trainer.py`
- Create: `guardian/tests/test_training_sft_trainer.py`

**Interfaces:**

- Consumes: `TrainingPlan`, `TrainingSettings`, `sequence_length_bucket`, `validate_backend_constraints`; SageMaker v3:
  `from sagemaker.train import SFTTrainer`, `from sagemaker.train.common import TrainingType`, `from sagemaker.core.training.configs import Compute`, `from sagemaker.core.shapes import StoppingCondition`.
- Produces:
  - `build_sft_trainer(plan: TrainingPlan) -> SFTTrainer`: calls `validate_backend_constraints(plan.settings)`; constructs:

    ```python
    SFTTrainer(
        model=settings.base_model,
        training_type=TrainingType.FULL,
        model_package_group=settings.model_package_group,
        compute=Compute(instance_type=settings.instance_type, instance_count=1, enable_managed_spot_training=True),
        training_dataset=plan.locations.training_data_uri,
        s3_output_path=plan.locations.output_s3_uri,
        stopping_condition=StoppingCondition(
            max_runtime_in_seconds=settings.max_run,
            max_wait_time_in_seconds=settings.max_wait,
        ),
        sequence_length=sequence_length_bucket(settings.max_seq_length),
        base_job_name=plan.job_name,
    )
    ```

    Never pass `validation_dataset`.
  - `submit_sft_trainer(plan: TrainingPlan, *, dry_run: bool = False) -> str`: build trainer; call `trainer.train(wait=False, dry_run=dry_run, on_submit=capture)` (no `logs` arg); capture job name from `job.training_job_name`; return name or `plan.job_name` for dry run.
- Tests:
  - monkeypatch `SFTTrainer`, `Compute`, `StoppingCondition` fakes? To verify actual kwargs, easier use fake `SFTTrainer` class capturing kwargs while using real `Compute`/`StoppingCondition`; assert `training_type is TrainingType.FULL`, `compute.enable_managed_spot_training is True`, stopping fields match, `sequence_length == "2K"` for default 1536, `"validation_dataset" not in kwargs`, `training_dataset` exact URI.
  - test `sft-trainer` + `export_gguf` raises `ValueError` before instantiation.
  - test submit passes `wait=False`, `dry_run=True/False`, captures job name; assert `train` called once.
  - test default settings max_run/wait mapping.

- [ ] **Step 1: Write failing tests.**
- [ ] **Step 2: Run failing tests**

Run: `uv run --project guardian -m pytest guardian/tests/test_training_sft_trainer.py -q`
Expected: FAIL.

- [ ] **Step 3: Implement** `sft_trainer.py` with exact constructor fields and no `validation_dataset`.
- [ ] **Step 4: Run passing tests**

Run: `uv run --project guardian -m pytest guardian/tests/test_training_sft_trainer.py -q`
Expected: all pass.

---

### Task 6: Remote container entrypoint, pinned requirements, and GGUF handling

**Files:**

- Create: `guardian/src/guardian/training/remote/__init__.py`
- Create: `guardian/src/guardian/training/remote/entrypoint.py`
- Create: `guardian/src/guardian/training/remote/requirements.txt`
- Create: `guardian/src/guardian/training/remote/llama_cpp_commit.txt`
- Create: `guardian/tests/test_training_remote.py`

**Interfaces:**

- Consumes: container filesystem paths `/opt/ml/input/data/train/train.jsonl`, `/opt/ml/checkpoints`, `/opt/ml/model`; env `HF_TOKEN`; HF base model.
- Produces in `entrypoint.py` (importable locally without torch/datasets installed by keeping heavy imports inside `main`/functions):
  - `parse_bool(value: str) -> bool`
  - `parse_args(argv: list[str] | None = None) -> argparse.Namespace` with args: `--model-id` (required), `--dataset-path` default `/opt/ml/input/data/train/train.jsonl`, `--output-repo` (required), `--epochs` int default 1, `--learning-rate` float default 2e-5, `--batch-size` int default 4, `--max-seq-length` int default 1536, `--completion-only` str default `"true"`, `--export-gguf` str default `"false"`, `--quant` default `"Q4_K_M"`, `--seed` int default 2026, `--checkpoint-dir` default `/opt/ml/checkpoints`, `--model-dir` default `/opt/ml/model`, `--llama-cpp-commit` default read from `llama_cpp_commit.txt`.
  - `require_vocab_match(tokenizer_length: int, config_vocab_size: int) -> None` raising `ValueError("tokenizer/model vocab mismatch: tokenizer=..., model.config.vocab_size=...")`.
  - `encode_messages(tokenizer, messages, max_seq_length: int, *, completion_only: bool) -> dict[str, list[int]] | None`: use `tokenizer.apply_chat_template`; for completion-only tokenize prompt (messages except assistant + `add_generation_prompt=True`) and full text; assert full prefix equals prompt; labels = `[-100] * len(prompt_ids) + full_ids[len(prompt_ids):]`; return None if over `max_seq_length`; non-completion-only labels = ids. Returns dict with `input_ids`, `attention_mask`, `labels`.
  - `find_latest_checkpoint(directory: Path) -> Path | None`: choose highest numeric `checkpoint-<N>` subdir.
  - `ensure_llama_control_tokens(tokenizer) -> None`: if `"</s>"` in vocab and not in `all_special_tokens`, add it via `add_special_tokens({"additional_special_tokens": [...]})` so llama.cpp conversion sees control metadata; called before saving/conversion.
  - `main(argv=None) -> None`: lazy imports `datasets`, `transformers`, `trainer`, `huggingface_hub`; load JSONL `messages`; map `encode_messages`; drop overlong; set pad token to eos if missing; load model `torch_dtype=torch.bfloat16`; validate vocab; build `TrainingArguments` (`output_dir=checkpoint_dir`, `num_train_epochs`, `per_device_train_batch_size`, `learning_rate`, `bf16=True`, `logging_steps=10`, `save_strategy="steps"`, `save_steps=50`, `save_total_limit=2`, `report_to=[]`, `remove_unused_columns=False`, `gradient_checkpointing=True`, `seed`); `Trainer` with dynamic pad collator (`label_pad_token_id=-100`, pad to eos); `resume_from_checkpoint=find_latest_checkpoint(...)`; save model/tokenizer to `/opt/ml/model`; call `ensure_llama_control_tokens(tokenizer)`; save tokenizer; upload `/opt/ml/model` safetensors to HF output repo first; if `export_gguf`: clone llama.cpp at pinned commit into temp dir, run `convert_hf_to_gguf.py --outtype f16`, build/use `llama-quantize` (cmake build target if needed), quantize to requested `--quant`, upload file named `guardian-{quant}.gguf` to HF; log counts/metrics; never log `HF_TOKEN`.

  `requirements.txt` exact:

  ```text
  transformers==5.27.1
  datasets==5.2.0
  accelerate==1.16.0
  huggingface-hub==2.8.0
  safetensors==0.8.0
  gguf==0.19.0
  ```

  `llama_cpp_commit.txt`: `2af3213395dbb57d926a39caea6b22fbde484e5c`

- Tests in `test_training_remote.py`:
  - parse_bool accepts true/false/1/0; rejects other; parse_args defaults and required args.
  - vocab mismatch raises with both numbers; match passes.
  - fake tokenizer class implementing `apply_chat_template` and `__call__`: assert completion-only labels first prompt tokens are `-100`, assistant tail equals ids; overlong returns None; mismatch prefix raises; `completion_only=False` labels equal input ids.
  - `find_latest_checkpoint` creates `checkpoint-9`, `checkpoint-10`, returns `checkpoint-10`; missing dir None.
  - ensure_llama_control_tokens fake tokenizer marks `</s>` once.
  - requirements pin contents exact; `llama_cpp_commit.txt` exact 40-char commit; `remote_source_dir()` files exist (entrypoint, requirements, commit file); `importlib.resources.files("guardian.training.remote").joinpath("requirements.txt").is_file()` is True (confirm Hatch wheel includes them; adjust package data if not).
  - Importing `entrypoint` in local tests must not import torch/datasets/transformers.

- [ ] **Step 1: Write failing tests.**
- [ ] **Step 2: Run failing tests**

Run: `uv run --project guardian -m pytest guardian/tests/test_training_remote.py -q`
Expected: FAIL.

- [ ] **Step 3: Implement** remote files. Keep `entrypoint.py` top-level imports stdlib only; use helper functions and lazy imports in `main`; keep HF token masked in logs.
- [ ] **Step 4: Run passing tests**

Run: `uv run --project guardian -m pytest guardian/tests/test_training_remote.py -q`
Expected: all pass.

---

### Task 7: Job monitoring, logs, and completion summary

**Files:**

- Create: `guardian/src/guardian/training/monitor.py`
- Modify: `guardian/src/guardian/ui.py`
- Create: `guardian/tests/test_training_monitor.py`
- Modify: `guardian/tests/test_ui.py`

**Interfaces:**

- Consumes: boto3 Session client `"sagemaker"` and `"logs"`; Rich console; `TrainingPlan`/`TrainingPreview` for summary context optionally.
- Produces:
  - `@dataclass(frozen=True) class JobOutcome: job_name: str; status: str; billable_seconds: int; training_seconds: int; failure_reason: str`
  - `console_job_url(region: str, job_name: str) -> str`: `https://{region}.console.aws.amazon.com/sagemaker/home?region={region}#/jobs/{job_name}`
  - `describe_job(sagemaker_client, job_name: str) -> JobOutcome`: parse `TrainingJobStatus`, `BillableTimeInSeconds`/`TrainingTimeInSeconds` defaults 0, `FailureReason` default `""`.
  - `stream_job_logs(session, job_name: str, console: Console, *, poll_interval: float = 10.0, sleep=time.sleep) -> None` (or simpler best-effort: call `logs.filter_log_events(logGroupName="/aws/sagemaker/TrainingJobs", logStreamNamePrefix=job_name)` and print messages; ignore `ResourceNotFoundException`; tests fake logs client).
  - `wait_for_job(session, job_name: str, console: Console, *, poll_interval: float = 10.0, sleep=time.sleep) -> JobOutcome`: poll `describe_job` until status in `{"Completed", "Failed", "Stopped"}`; print status lines; return final outcome; no infinite loop.
  - `ui.py`: `render_job_link(console, url: str) -> None`; `render_training_summary(console, outcome: JobOutcome, *, max_run_seconds: int, backend: TrainingBackend, output_repo: str | None = None, quant: str | None = None, model_package_arn: str | None = None) -> None`: table with status, billable seconds/minutes, training seconds, hard max run, backend; prints model package ARN or output repo; if `Completed` and `output_repo`/`quant`, prints exact eval command `uv run --project guardian guardian-eval --model-repo {output_repo}:{quant}`; on Failed/Stopped includes failure reason.
- Tests:
  - fake session/client statuses `InProgress` -> `Completed`: `wait_for_job` returns outcome, sleeps once, fields parsed; fake status `Failed` returns failure reason.
  - describe_job missing billable fields -> 0.
  - `console_job_url` exact URL.
  - `stream_job_logs` calls filter with log group `/aws/sagemaker/TrainingJobs` and prints message; missing log group does not raise.
  - UI summary includes "billable", seconds, max run, eval command for completed custom job, failure reason for failed job.

- [ ] **Step 1: Write failing tests.**
- [ ] **Step 2: Run failing tests**

Run: `uv run --project guardian -m pytest guardian/tests/test_training_monitor.py guardian/tests/test_ui.py -q`
Expected: FAIL.

- [ ] **Step 3: Implement** monitor helpers and UI summary; catch `ClientError` on log fetch.
- [ ] **Step 4: Run passing tests**

Run: `uv run --project guardian -m pytest guardian/tests/test_training_monitor.py guardian/tests/test_ui.py -q`
Expected: all pass.

---

### Task 8: `guardian-eval train` CLI command, docs, and full verification

**Files:**

- Modify: `guardian/src/guardian/cli.py`
- Modify: `guardian/tests/test_cli.py` (or create `guardian/tests/test_training_cli.py`)
- Modify: `guardian/README.md`
- No removal of `sagemaker`/`optimum` in `guardian/pyproject.toml`; optionally run `uv add --project guardian boto3` if boto3 is imported directly (keep sagemaker/optimum intact).

**Interfaces:**

- Consumes: all Task 1–7 interfaces.
- Produces: `@app.command("train", context_settings=HELP_CONTEXT, epilog=TRAIN_EPILOG)` `train_command(...)` with exact options/defaults from spec; `TRAIN_EPILOG` examples with `--dry-run`, spot/cost notes, and confirmation warning. CLI behavior:
  1. `TrainingSettings()` + `merge_training_settings` with CLI overrides; `ValidationError` -> `render_error` + exit 2.
  2. `validate_backend_constraints`; `resolve_hf_token`; `resolve_aws_identity`; `validate_hf_access`; catch `ValueError`, boto/HF errors -> `render_error` + exit 2.
  3. Use `tempfile.TemporaryDirectory(prefix="guardian-train-")`; `build_training_plan(settings, aws, Path(tmp))`.
  4. `render_training_preview(stdout_console, plan.preview)`; `render_training_confirmation_banner(stdout_console)`.
  5. If `dry_run`: print `[dim]Dry run: no AWS resources were submitted.[/dim]`; exit 0.
  6. If `yes`: proceed; elif `no_input`: `render_error` "training submission requires --yes with --no-input" + exit 2; else `typer.confirm("Submit this SageMaker training job to AWS?", default=False)`; false -> print `Guardian training cancelled.` and exit 0.
  7. After yes: if backend `model-trainer`: `ensure_output_repo(settings, token)`; `upload_dataset(aws, plan.locations.training_data_uri, plan.dataset.path)`; `job_name = submit_model_trainer(plan, token)`. If `sft-trainer`: `upload_dataset(...)`; `job_name = submit_sft_trainer(plan)`. (No HF repo creation for sft.)
  8. Print submitted job name and `console_job_url`; if `wait` is False exit 0. If wait: create `boto3.Session(region_name=aws.region)`; `stream_job_logs(session, job_name, stdout_console)` (best-effort), `outcome = wait_for_job(session, job_name, stdout_console)`; render summary with `max_run_seconds=settings.max_run`; if status != "Completed" exit 2, else exit 0.
  9. Catch operation errors (`ValueError`, `RuntimeError`, `OSError`, botocore `ClientError`/`BotoCoreError`, HF errors) -> `render_error` exit 2; never print HF token.
- Tests:
  - `train -h` includes command options, "Spot", "1800", "30 minutes" or equivalent, `--dry-run`, examples.
  - `train --dry-run` with monkeypatched preflight/plan: exit 0; output includes `AWS_PREVIEW_BANNER`, `Spot`, `True (enforced)`, S3 URIs, `<redacted>`, and NOT raw token; assert `ensure_output_repo`, `upload_dataset`, `submit_model_trainer`, `submit_sft_trainer` never called.
  - interactive No (`input="n\n"`): exit 0, output includes "cancelled", no write/submit mocks called; banner/preview still shown.
  - `--no-input` without `--yes`: exit 2, no writes.
  - `--yes` custom backend: exit 0; assert export/prepare called with train split, `ensure_output_repo` + `upload_dataset` + `submit_model_trainer` called after confirmation; wait mocked returns `JobOutcome(status="Completed", ...)`; summary includes eval command when `--export-gguf --quant Q4_K_M`.
  - `--yes --backend sft-trainer`: calls `submit_sft_trainer`, not `ensure_output_repo`; `--export-gguf` fails exit 2 before submission.
  - defaults/config flags forwarded: `--max-run 600` preview includes `10m (600s)`; `--max-wait 900`; `--max-rows` and `--seed` passed to dataset preparation; no `validation` split load.
  - `--yes --no-wait`: submit called, wait not called, exit 0.
  - `--role-arn`/region env settings reach plan; HF token redaction test.
- README: add **SageMaker Spot training** section with:
  - command examples (`uv run --project guardian guardian-eval train --dry-run ...`, actual `--yes` example with `--max-run 1800 --export-gguf --quant Q4_K_M`).
  - explicit warning banner text, spot-only, default 30m/max-wait, max-rows default 5000, both backends and SFT limitations, env vars (`GUARDIAN_SAGEMAKER_ROLE_ARN`, `HF_TOKEN`, `GUARDIAN_MAX_RUN`), data from `train` only, no validation split.
  - note that `--yes` skips prompt but preview/banner still print.

- [ ] **Step 1: Write failing CLI tests** using `CliRunner`, monkeypatches for `prepare_training_dataset`/`resolve_aws_identity`/`validate_hf_access`/`build_training_plan` as needed; assert all cases above.
- [ ] **Step 2: Run failing CLI tests**

Run: `uv run --project guardian -m pytest guardian/tests/test_cli.py -q`
Expected: FAIL.

- [ ] **Step 3: Implement** `train` command and docs; ensure `TRAIN_EPILOG` and help panels use existing style; make sure `without` subcommand root callback unaffected (`ctx.invoked_subcommand`).
- [ ] **Step 4: Run CLI tests and full suite**

Run: `uv run --project guardian -m pytest guardian/tests -q`
Expected: all pass (existing + new tests). If `boto3` direct imports added, run `uv add --project guardian boto3` first and confirm `sagemaker`/`optimum` remain in `guardian/pyproject.toml`.

- [ ] **Step 5: Pylint errors-only and docs checks**

Run: `uv run --project guardian python -m pylint guardian/src/guardian guardian/tests --errors-only --score=n`
Expected: exit 0 / no errors.

Run (with `node_modules/.bin` on PATH if needed): `moon run root:docs`
Expected: docs build passes. Do not commit.
