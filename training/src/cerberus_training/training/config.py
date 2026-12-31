"""Training backend configuration, validated settings, and naming helpers."""

from __future__ import annotations

import re
import secrets
from collections.abc import Mapping
from datetime import datetime, timezone
from enum import Enum
from typing import Literal

from pydantic import AliasChoices, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from cerberus_training.training.diagnostics import (
    Diagnostic,
    DiagnosticError,
    diagnostic_flag,
    redact_value,
)

AWS_PREVIEW_BANNER = (
    "HERE IS WHAT IS BEING SENT TO AWS FOR INFERENCE, "
    "MAKE SURE YOU DOUBLE CHECK BEFORE HITTING YES"
)
DEFAULT_BASE_MODEL = "Janat96/guardian-qwen-latin"
DEFAULT_MAX_RUN_SECONDS = 1800
DEFAULT_MAX_WAIT_PADDING_SECONDS = 1800
DEFAULT_MAX_ROWS = 5000
DEFAULT_SEED = 2026
DEFAULT_MAX_SEQ_LENGTH = 1536
DEFAULT_INSTANCE_TYPE = "ml.g5.xlarge"
DEFAULT_QUANT = "Q4_K_M"
DEFAULT_MODEL_PACKAGE_GROUP = "guardian-sft-models"
DEFAULT_SFT_COMPUTE = "serverless"
DEFAULT_SFT_TRAINING_TYPE = "lora"
SUPPORTED_QUANTS = ("Q4_0", "Q4_K_M", "Q5_K_M", "Q8_0")

_SEQUENCE_LENGTH_BUCKETS = (
    ("1K", 1024),
    ("2K", 2048),
    ("4K", 4096),
    ("8K", 8192),
    ("16K", 16384),
    ("32K", 32768),
    ("64K", 65536),
    ("128K", 131072),
)
_AWS_REGION_PATTERN = re.compile(r"^[a-z]{2}(?:-[a-z0-9]+)+-\d+$")
_S3_BUCKET_PATTERN = re.compile(r"^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$")
_MAX_JOB_NAME_LENGTH = 63


class TrainingBackend(str, Enum):
    """SageMaker training backends supported by guardian-eval train."""

    MODEL_TRAINER = "model-trainer"
    SFT_TRAINER = "sft-trainer"


class TrainingSettings(BaseSettings):
    """Runtime configuration for guardian-eval train."""

    model_config = SettingsConfigDict(
        env_prefix="GUARDIAN_",
        env_file=".env",
        extra="ignore",
        populate_by_name=True,
    )

    backend: TrainingBackend = TrainingBackend.MODEL_TRAINER
    base_model: str = DEFAULT_BASE_MODEL
    dataset: str = "Janat96/guardian-dataset-english"
    dataset_s3_uri: str | None = None
    output_repo: str = "Janat96/guardian-qwen-latin-sft"
    output_revision: str | None = None
    epochs: int = Field(default=1, gt=0)
    learning_rate: float = Field(default=2e-5, gt=0)
    batch_size: int = Field(default=4, ge=1)
    gradient_accumulation_steps: int = Field(default=1, ge=1)
    max_seq_length: int = Field(default=DEFAULT_MAX_SEQ_LENGTH, ge=128, le=131072)
    completion_only: bool = True
    use_liger_kernel: bool = True
    gradient_checkpointing: bool = False
    save_steps: int = Field(default=1000, ge=1)
    dataloader_num_workers: int = Field(default=2, ge=0)
    max_rows: int = Field(default=DEFAULT_MAX_ROWS, ge=0)
    seed: int = DEFAULT_SEED
    instance_type: str = Field(default=DEFAULT_INSTANCE_TYPE, min_length=1)
    spot: bool = True
    sagemaker_role_arn: str = ""
    region: str | None = None
    max_run: int = Field(default=DEFAULT_MAX_RUN_SECONDS, gt=0)
    max_wait: int | None = Field(default=None, gt=0)
    s3_bucket: str | None = None
    s3_prefix: str = "guardian/training"
    wait: bool = True
    export_gguf: bool = False
    quant: str = DEFAULT_QUANT
    mlflow_enabled: bool = True
    mlflow_tracking_uri: str | None = None
    mlflow_experiment: str = "guardian-train"
    model_package_group: str = DEFAULT_MODEL_PACKAGE_GROUP
    sft_compute: Literal["serverless", "serverful"] | None = None
    sft_training_type: Literal["lora", "full"] | None = None
    accept_eula: bool | None = None
    hf_token: SecretStr | None = Field(
        default=None,
        validation_alias=AliasChoices("HF_TOKEN", "GUARDIAN_HF_TOKEN"),
    )

    # pyrefly: ignore[partially-unknown-type]
    @field_validator("base_model", "dataset", "output_repo")
    @classmethod
    # pyrefly: ignore[implicit-any-parameter]
    def validate_identifier(cls, value: str, info) -> str:
        """Reject empty model/dataset/repository identifiers with field context."""
        cleaned = value.strip()
        # pyrefly: ignore[implicit-bool]
        if not cleaned:
            # pyrefly: ignore[unknown-attribute-access, unknown-variable-type]
            field_name = info.field_name
            raise ValueError(
                # pyrefly: ignore[implicit-bool, unknown-argument-type]
                f"{field_name} must not be empty; pass "
                f"{diagnostic_flag(field_name) or field_name}"
            )
        return cleaned

    @field_validator("dataset_s3_uri")
    @classmethod
    def validate_dataset_s3_uri(cls, value: str | None) -> str | None:
        """Require explicit reused S3 datasets to target an S3 JSONL object URI."""
        if value is None:
            return None
        cleaned = value.strip()
        # pyrefly: ignore[implicit-bool]
        if not cleaned or any(char.isspace() for char in cleaned):
            raise ValueError(
                "dataset_s3_uri must not be empty or contain spaces; pass s3://<bucket>/<key>.jsonl"
            )
        if not cleaned.startswith("s3://"):
            raise ValueError(
                f"dataset_s3_uri '{value}' must start with s3://"
            )
        bucket, separator, key = cleaned[len("s3://") :].partition("/")
        # pyrefly: ignore[implicit-bool]
        if not bucket or not _S3_BUCKET_PATTERN.fullmatch(bucket) or ".." in bucket:
            raise ValueError(
                f"dataset_s3_uri '{value}' has an invalid S3 bucket name"
            )
        # pyrefly: ignore[implicit-bool]
        if not separator or not key or key.endswith("/") or any(part == ".." for part in key.split("/")):
            raise ValueError(
                f"dataset_s3_uri '{value}' must name an S3 object key (e.g. s3://bucket/train.jsonl)"
            )
        return cleaned

    @field_validator("output_revision")
    @classmethod
    def validate_output_revision(cls, value: str | None) -> str | None:
        """Require explicit Hugging Face output revisions to target a non-default branch."""
        if value is None:
            return None
        cleaned = value.strip().strip("/")
        # pyrefly: ignore[implicit-bool]
        if not cleaned or any(char.isspace() for char in cleaned):
            raise ValueError(
                "output_revision must not be empty or contain spaces; omit it "
                "for an automatic runs/<job-name> branch, or pass --output-revision BRANCH"
            )
        lowered = cleaned.lower()
        if lowered in {"main", "master", "head"} or lowered.startswith("refs/") or ".." in cleaned:
            raise ValueError(
                f"output_revision '{value}' must name a new branch rather than main/master/refs"
            )
        return cleaned

    @field_validator("s3_bucket")
    @classmethod
    def validate_s3_bucket(cls, value: str | None) -> str | None:
        """Reject empty or malformed explicit S3 bucket names."""
        if value is None:
            return None
        cleaned = value.strip()
        # pyrefly: ignore[implicit-bool]
        if not cleaned:
            raise ValueError(
                "s3_bucket must not be empty; omit it to derive the default bucket "
                "sagemaker-<region>-<account>, or pass --s3-bucket NAME"
            )
        # pyrefly: ignore[implicit-bool]
        if not _S3_BUCKET_PATTERN.fullmatch(cleaned) or ".." in cleaned:
            raise ValueError(
                f"s3_bucket '{value}' is not a valid S3 bucket name "
                "(expected lowercase letters, digits, hyphens, dots; e.g. my-bucket)"
            )
        return cleaned

    @field_validator("s3_prefix")
    @classmethod
    def validate_s3_prefix(cls, value: str) -> str:
        """Normalize an S3 key prefix and reject absolute or empty segments."""
        cleaned = value.strip().strip("/")
        if any(part == ".." for part in cleaned.split("/")):
            raise ValueError("s3_prefix must not contain '..' path segments")
        return cleaned

    @field_validator("region")
    @classmethod
    def validate_region(cls, value: str | None) -> str | None:
        """Reject malformed AWS region codes before any AWS calls are made."""
        if value is None:
            return None
        region = value.strip()
        # pyrefly: ignore[implicit-bool]
        if not _AWS_REGION_PATTERN.fullmatch(region):
            raise ValueError(
                f"region '{value}' is not a valid AWS region code "
                "(expected e.g. us-east-1)"
            )
        return region

    @model_validator(mode="after")
    def validate_cost_and_artifact_settings(self) -> TrainingSettings:
        """Apply the wait default and reject unsafe configurations."""
        if self.max_wait is None:
            object.__setattr__(
                self,
                "max_wait",
                self.max_run + DEFAULT_MAX_WAIT_PADDING_SECONDS,
            )
        # pyrefly: ignore[unsupported-operation]
        if self.max_wait <= self.max_run:
            raise ValueError("max_wait must be greater than max_run")
        if self.output_repo == self.base_model:
            raise ValueError("output_repo must be different from base_model")
        if self.export_gguf and self.quant not in SUPPORTED_QUANTS:
            raise ValueError(
                f"quant must be one of {', '.join(SUPPORTED_QUANTS)} when export_gguf is enabled"
            )
        return self

    @property
    def effective_sft_compute(self) -> Literal["serverless", "serverful"]:
        """Return the managed SFT compute mode used for submission."""
        # pyrefly: ignore[implicit-bool]
        return self.sft_compute or DEFAULT_SFT_COMPUTE

    @property
    def effective_sft_training_type(self) -> Literal["lora", "full"]:
        """Return the managed SFT training type used for submission."""
        # pyrefly: ignore[implicit-bool]
        return self.sft_training_type or DEFAULT_SFT_TRAINING_TYPE

    @property
    def accept_eula_enabled(self) -> bool:
        """Return whether the managed SFT EULA was explicitly accepted."""
        return bool(self.accept_eula)


def merge_training_settings(
    base: TrainingSettings,
    overrides: Mapping[str, object | None],
) -> TrainingSettings:
    """Apply explicit CLI overrides (non-None) over env/.env training settings."""
    values = base.model_dump()
    explicit = {key: value for key, value in overrides.items() if value is not None}
    values.update(explicit)
    if (
        "max_run" in explicit
        and "max_wait" not in explicit
        and "max_wait" not in base.model_fields_set
    ):
        values["max_wait"] = (
            # pyrefly: ignore[bad-argument-type]
            int(explicit["max_run"]) + DEFAULT_MAX_WAIT_PADDING_SECONDS
        )
    return TrainingSettings(**values)


def _bool_text(value: bool) -> str:
    return "true" if value else "false"


def build_model_trainer_hyperparameters(
    settings: TrainingSettings,
    *,
    default_revision: str | None = None,
) -> dict[str, str]:
    """Build string hyperparameters passed to the custom ModelTrainer entrypoint."""
    hyperparameters = {
        "model_id": settings.base_model,
        "output_repo": settings.output_repo,
        "epochs": str(settings.epochs),
        "learning_rate": str(settings.learning_rate),
        "batch_size": str(settings.batch_size),
        "gradient_accumulation_steps": str(settings.gradient_accumulation_steps),
        "max_seq_length": str(settings.max_seq_length),
        "completion_only": _bool_text(settings.completion_only),
        "use_liger_kernel": _bool_text(settings.use_liger_kernel),
        "gradient_checkpointing": _bool_text(settings.gradient_checkpointing),
        "save_steps": str(settings.save_steps),
        "dataloader_num_workers": str(settings.dataloader_num_workers),
        "export_gguf": _bool_text(settings.export_gguf),
        "quant": settings.quant,
        "seed": str(settings.seed),
    }
    output_revision = settings.output_revision or default_revision
    if output_revision is not None:
        hyperparameters["output_revision"] = output_revision
    if settings.dataset_s3_uri is not None:
        filename = settings.dataset_s3_uri.rsplit("/", 1)[-1]
        if filename != "train.jsonl":
            hyperparameters["dataset_path"] = f"/opt/ml/input/data/train/{filename}"
    return hyperparameters


def sequence_length_bucket(max_seq_length: int) -> str:
    """Return the smallest SageMaker SFT sequence-length bucket covering the value."""
    if max_seq_length < 1:
        raise ValueError("max_seq_length must be positive")
    for label, limit in _SEQUENCE_LENGTH_BUCKETS:
        if max_seq_length <= limit:
            return label
    raise ValueError("max_seq_length must be at most 131072")


def make_job_name(
    backend: TrainingBackend,
    *,
    now: datetime | None = None,
    suffix: str | None = None,
) -> str:
    """Build a SageMaker-safe unique training job name."""
    # pyrefly: ignore[implicit-bool]
    timestamp = (now or datetime.now(timezone.utc)).strftime("%Y%m%d-%H%M%S")
    token = suffix if suffix is not None else secrets.token_hex(3)
    raw = f"guardian-{backend.value}-{timestamp}-{token}"
    # pyrefly: ignore[unknown-attribute-access, unknown-variable-type]
    sanitized = re.sub(r"[^A-Za-z0-9-]", "-", raw)
    # pyrefly: ignore[no-any-return-implicit]
    return sanitized[:_MAX_JOB_NAME_LENGTH]


def _raise_diagnostic(
    summary: str,
    *,
    field: str | None = None,
    value: object | None = None,
    expected: str | None = None,
    hints: tuple[str, ...] = (),
) -> None:
    raise DiagnosticError(
        Diagnostic(
            summary=summary,
            field=field,
            value=value,
            expected=expected,
            hints=hints,
        )
    )


def validate_backend_constraints(settings: TrainingSettings) -> None:
    """Validate argument combinations and backend-specific applicability."""
    is_sft = settings.backend is TrainingBackend.SFT_TRAINER
    if is_sft:
        if settings.export_gguf:
            _raise_diagnostic(
                "Managed sft-trainer does not export GGUF",
                field="export_gguf",
                value=True,
                expected="False for sft-trainer",
                hints=(
                    "--export-gguf is only supported with --backend model-trainer.",
                    "Use --backend model-trainer for GGUF export, or pass --no-export-gguf.",
                ),
            )
        # pyrefly: ignore[implicit-bool]
        if not settings.model_package_group.strip():
            _raise_diagnostic(
                "model_package_group is required for serverless sft-trainer",
                field="model_package_group",
                value=settings.model_package_group,
                expected="non-empty model package group name or ARN",
                hints=(
                    "Pass --model-package-group NAME (default: guardian-sft-models).",
                ),
            )
        if (
            "/" in settings.base_model
            and not settings.base_model.startswith("arn:aws:sagemaker:")
        ):
            _raise_diagnostic(
                "sft-trainer needs a SageMaker Hub model ID or model-package ARN as --base-model",
                field="base_model",
                value=settings.base_model,
                expected=(
                    "SageMaker Hub model ID (no '/') or "
                    "arn:aws:sagemaker:<region>:<account>:model-package/<group>/<version>"
                ),
                hints=(
                    "Pass --base-model <Hub model id> or a SageMaker model-package ARN; "
                    "discover supported models with SFTTrainer.list_supported_models().",
                    "Use --backend model-trainer if you intend to train a Hugging Face repo ID.",
                ),
            )
        _reject_model_trainer_only_values(settings)
        if settings.effective_sft_compute == "serverless":
            if settings.instance_type != DEFAULT_INSTANCE_TYPE:
                _raise_diagnostic(
                    "--instance-type is not used by serverless sft-trainer",
                    field="instance_type",
                    value=settings.instance_type,
                    expected=(
                        f"omit or use default {DEFAULT_INSTANCE_TYPE}; "
                        "pass --sft-compute serverful to choose an instance"
                    ),
                    hints=(
                        "Use --sft-compute serverful --instance-type TYPE, "
                        "or remove --instance-type for serverless.",
                    ),
                )
        elif settings.model_package_group != DEFAULT_MODEL_PACKAGE_GROUP:
            _raise_diagnostic(
                "--model-package-group is not used by serverful sft-trainer",
                field="model_package_group",
                value=settings.model_package_group,
                expected=(
                    f"omit or default {DEFAULT_MODEL_PACKAGE_GROUP}; "
                    "serverful SFT artifacts write to S3"
                ),
                hints=(
                    "Remove --model-package-group, or use --sft-compute serverless "
                    "to register a model package.",
                ),
            )
        return

    # model-trainer validations
    if settings.sft_compute is not None:
        _raise_diagnostic(
            "--sft-compute only applies to --backend sft-trainer",
            field="sft_compute",
            value=settings.sft_compute,
            expected="omit for model-trainer",
            hints=(
                "model-trainer uses managed Spot by default, or pass --no-spot for on-demand instances.",
            ),
        )
    if settings.sft_training_type is not None:
        _raise_diagnostic(
            "--sft-training-type only applies to --backend sft-trainer",
            field="sft_training_type",
            value=settings.sft_training_type,
            expected="omit for model-trainer",
            hints=("model-trainer uses its custom entrypoint hyperparameters.",),
        )
    if settings.accept_eula is not None:
        _raise_diagnostic(
            "--accept-eula only applies to --backend sft-trainer",
            field="accept_eula",
            value=settings.accept_eula,
            expected="omit for model-trainer",
            hints=("Remove --accept-eula/--no-accept-eula for model-trainer.",),
        )
    if settings.model_package_group != DEFAULT_MODEL_PACKAGE_GROUP:
        _raise_diagnostic(
            "--model-package-group only applies to --backend sft-trainer",
            field="model_package_group",
            value=settings.model_package_group,
            expected="omit for model-trainer",
            hints=("Remove --model-package-group for model-trainer.",),
        )


def _reject_model_trainer_only_values(settings: TrainingSettings) -> None:
    model_trainer_only: tuple[tuple[str, object, object], ...] = (
        ("output_repo", settings.output_repo, "Janat96/guardian-qwen-latin-sft"),
        ("output_revision", settings.output_revision, None),
        ("epochs", settings.epochs, 1),
        ("learning_rate", settings.learning_rate, 2e-5),
        ("batch_size", settings.batch_size, 4),
        ("gradient_accumulation_steps", settings.gradient_accumulation_steps, 1),
        ("completion_only", settings.completion_only, True),
        ("use_liger_kernel", settings.use_liger_kernel, True),
        ("gradient_checkpointing", settings.gradient_checkpointing, False),
        ("save_steps", settings.save_steps, 1000),
        ("dataloader_num_workers", settings.dataloader_num_workers, 2),
        ("quant", settings.quant, DEFAULT_QUANT),
    )
    for field_name, value, default in model_trainer_only:
        if value != default:
            _raise_diagnostic(
                # pyrefly: ignore[implicit-bool]
                f"{diagnostic_flag(field_name) or field_name} only applies to --backend model-trainer",
                field=field_name,
                value=value,
                expected=f"omit or use default {default!r} for sft-trainer",
                hints=(
                    "Remove this model-trainer-only option, or use --backend model-trainer.",
                    "For managed SFT tuning, use supported SFTTrainer recipe/hyperparameter options.",
                ),
            )


ENVIRONMENT_VALUE_MAX_LENGTH = 512


def resolve_hf_token(settings: TrainingSettings) -> str:
    """Return a validated Hugging Face token or raise a structured diagnostic."""
    if settings.hf_token is None:
        raise DiagnosticError(
            Diagnostic(
                summary="HF_TOKEN is required for SageMaker training",
                field="hf_token",
                value="<redacted>",
                expected="a valid Hugging Face token",
                hints=(
                    "Set HF_TOKEN or GUARDIAN_HF_TOKEN in the environment or .env.",
                ),
            )
        )
    raw = settings.hf_token.get_secret_value()
    token = raw.strip()
    if not token:
        raise DiagnosticError(
            Diagnostic(
                summary="HF_TOKEN is empty",
                field="hf_token",
                value="<redacted>",
                expected="a non-empty Hugging Face token",
                hints=(
                    "Set HF_TOKEN or GUARDIAN_HF_TOKEN to a valid token.",
                ),
            )
        )
    if any(char.isspace() for char in token):
        raise DiagnosticError(
            Diagnostic(
                summary="HF_TOKEN contains whitespace or newline characters",
                field="hf_token",
                value="<redacted>",
                expected="a single-line Hugging Face token without spaces",
                reason=f"token length is {len(token)} characters",
                hints=(
                    "Check how HF_TOKEN is set (shell variable, .env quoting); remove newlines/spaces.",
                ),
            )
        )
    if len(token) > ENVIRONMENT_VALUE_MAX_LENGTH:
        raise DiagnosticError(
            Diagnostic(
                summary="HF_TOKEN is too long for SageMaker training environment",
                field="hf_token",
                value="<redacted>",
                expected=(
                    f"a Hugging Face token of at most {ENVIRONMENT_VALUE_MAX_LENGTH} characters"
                ),
                reason=(
                    f"HF_TOKEN length is {len(token)} characters; SageMaker environment "
                    f"map values must be {ENVIRONMENT_VALUE_MAX_LENGTH} characters or fewer"
                ),
                hints=(
                    "Check HF_TOKEN/.env for accidental extra content; a typical HF token is ~37 characters.",
                    "The token value is redacted and is not printed in previews or diagnostics.",
                ),
            )
        )
    return token


def validate_environment_map(environment: Mapping[str, str]) -> None:
    """Validate SageMaker environment map values before sending them to AWS."""
    for key, value in environment.items():
        # pyrefly: ignore[implicit-bool]
        if not isinstance(key, str) or not key:
            raise DiagnosticError(
                Diagnostic(
                    summary="Invalid SageMaker environment map key",
                    field="environment",
                    value=repr(key),
                    expected="non-empty environment variable name",
                )
            )
        if not isinstance(value, str):
            raise DiagnosticError(
                Diagnostic(
                    summary=f"SageMaker environment value for {key} must be a string",
                    field=f"environment.{key}",
                    value=redact_value(key, value),
                    expected="a string of 0..512 characters",
                )
            )
        if len(value) > ENVIRONMENT_VALUE_MAX_LENGTH:
            raise DiagnosticError(
                Diagnostic(
                    summary=f"SageMaker environment value for {key} is too long",
                    field=f"environment.{key}",
                    value="<redacted>" if "TOKEN" in key.upper() else value,
                    expected=(
                        f"a string of at most {ENVIRONMENT_VALUE_MAX_LENGTH} characters"
                    ),
                    reason=(
                        f"{key} length is {len(value)} characters; SageMaker environment "
                        f"map values must be {ENVIRONMENT_VALUE_MAX_LENGTH} characters or fewer"
                    ),
                    hints=(
                        "Check the corresponding CLI/env value for accidental extra content.",
                    ),
                )
            )
