"""S3 layout, preview payload, and full training plan construction."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import assert_never

from sagemaker.core import image_uris

from guardian.training.config import (
    TrainingBackend,
    TrainingSettings,
    make_job_name,
    sequence_length_bucket,
)
from guardian.training.dataset import PreparedDataset, prepare_training_dataset
from guardian.training.preflight import AwsIdentity

REDACTED = "<redacted>"


@dataclass(frozen=True)
class S3Locations:
    """S3 bucket, prefix, and artifact URIs for one training job."""

    bucket: str
    prefix: str
    training_data_uri: str
    output_s3_uri: str
    checkpoint_s3_uri: str


@dataclass(frozen=True)
class TrainingPreview:
    """Serializable preview of everything that will be sent to AWS."""

    backend: TrainingBackend | str
    job_name: str
    region: str
    role_arn: str
    instance_type: str
    instance_count: int
    spot: bool
    compute_mode: str
    max_run_seconds: int
    max_wait_seconds: int | None
    base_model: str
    dataset: str
    dataset_rows: int
    approve_count: int
    deny_count: int
    dataset_sha256: str
    training_data_uri: str
    output_s3_uri: str
    checkpoint_s3_uri: str
    output_repo: str
    export_gguf: bool
    quant: str
    hyperparameters: Mapping[str, str]
    environment: Mapping[str, str]
    training_image: str | None
    source_files: tuple[str, ...]
    model_package_group: str
    warnings: tuple[str, ...]
    sequence_length: str | None = None
    training_type: str | None = None
    accept_eula: bool | None = None

    def to_dict(self) -> dict[str, object]:
        """Return a JSON-serializable preview payload."""
        return {
            "backend": _display_value(self.backend),
            "job_name": self.job_name,
            "region": self.region,
            "role_arn": self.role_arn,
            "instance_type": self.instance_type,
            "instance_count": self.instance_count,
            "spot": self.spot,
            "compute_mode": self.compute_mode,
            "max_run_seconds": self.max_run_seconds,
            "max_wait_seconds": self.max_wait_seconds,
            "base_model": self.base_model,
            "dataset": self.dataset,
            "dataset_rows": self.dataset_rows,
            "approve_count": self.approve_count,
            "deny_count": self.deny_count,
            "dataset_sha256": self.dataset_sha256,
            "training_data_uri": self.training_data_uri,
            "output_s3_uri": self.output_s3_uri,
            "checkpoint_s3_uri": self.checkpoint_s3_uri,
            "output_repo": self.output_repo,
            "export_gguf": self.export_gguf,
            "quant": self.quant,
            "hyperparameters": dict(self.hyperparameters),
            "environment": dict(self.environment),
            "training_image": self.training_image,
            "source_files": list(self.source_files),
            "model_package_group": self.model_package_group,
            "warnings": list(self.warnings),
            "sequence_length": self.sequence_length,
            "training_type": self.training_type,
            "accept_eula": self.accept_eula,
        }


@dataclass(frozen=True)
class TrainingPlan:
    """Complete local plan produced before confirmation and AWS writes."""

    settings: TrainingSettings
    aws: AwsIdentity
    job_name: str
    dataset: PreparedDataset
    locations: S3Locations
    training_image: str | None
    source_dir: Path | None
    preview: TrainingPreview


def _display_value(value: object) -> str:
    if isinstance(value, Enum):
        # pyrefly: ignore[unknown-argument-type, unknown-attribute-access]
        return str(value.value)
    return str(value)


def _normalized_prefix(prefix: str) -> str:
    return prefix.strip("/")


def build_s3_locations(
    aws: AwsIdentity,
    settings: TrainingSettings,
    job_name: str,
) -> S3Locations:
    """Compute the exact S3 input, output, and checkpoint URIs for a job."""
    prefix = _normalized_prefix(settings.s3_prefix)
    base = (
        f"s3://{aws.bucket}/{prefix}/{job_name}"
        if prefix  # pyrefly: ignore[implicit-bool]
        else f"s3://{aws.bucket}/{job_name}"
    )
    return S3Locations(
        bucket=aws.bucket,
        prefix=prefix,
        training_data_uri=f"{base}/datasets/train.jsonl",
        output_s3_uri=f"{base}/output",
        checkpoint_s3_uri=f"{base}/checkpoints",
    )


def resolve_training_image(region: str, instance_type: str) -> str:
    """Resolve the pinned Hugging Face DLC training image URI for a region."""
    # pyrefly: ignore[no-any-return-implicit, partially-unknown-type]
    return image_uris.retrieve(
        framework="huggingface",
        region=region,
        version="5.3.0",
        py_version="py312",
        instance_type=instance_type,
        image_scope="training",
        base_framework_version="pytorch2.9.0",
    )


def _remote_source_dir() -> Path:
    return Path(__file__).parent / "remote"


def _list_source_files(source_dir: Path | None) -> tuple[str, ...]:
    if source_dir is None or not source_dir.is_dir():
        return ()
    files: list[str] = []
    for path in sorted(source_dir.rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(source_dir)
        if "__pycache__" in relative.parts or path.suffix == ".pyc":
            continue
        files.append(relative.as_posix())
    return tuple(files)


def _bool_text(value: bool) -> str:
    return "true" if value else "false"


def _build_hyperparameters(settings: TrainingSettings) -> dict[str, str]:
    return {
        "model_id": settings.base_model,
        "output_repo": settings.output_repo,
        "epochs": str(settings.epochs),
        "learning_rate": str(settings.learning_rate),
        "batch_size": str(settings.batch_size),
        "max_seq_length": str(settings.max_seq_length),
        "completion_only": _bool_text(settings.completion_only),
        "export_gguf": _bool_text(settings.export_gguf),
        "quant": settings.quant,
        "seed": str(settings.seed),
    }


def _build_warnings(settings: TrainingSettings) -> tuple[str, ...]:
    warnings: list[str] = []
    if settings.max_rows == 0:
        warnings.append(
            "max_rows is 0: exporting all rows may exceed the "
            "max_run/max_wait limits."
        )
    backend = settings.backend
    match backend:
        case TrainingBackend.MODEL_TRAINER:
            if settings.export_gguf:
                warnings.append(
                    "GGUF export adds substantial runtime overhead and may exceed max_run."
                )
        case TrainingBackend.SFT_TRAINER:
            warnings.append(
                "sft-trainer backend uses SageMaker's managed SFT path; "
                "Hugging Face upload and GGUF export are not supported."
            )
            if settings.effective_sft_compute == "serverless":
                warnings.append(
                    "sft-trainer serverless compute does not use --instance-type."
                )
            else:
                warnings.append(
                    "sft-trainer serverful uses plain TrainingJobCompute "
                    "(on-demand), not managed Spot."
                )
        case _:
            assert_never(backend)
    return tuple(warnings)


def build_training_preview(
    settings: TrainingSettings,
    aws: AwsIdentity,
    job_name: str,
    dataset: PreparedDataset,
    locations: S3Locations,
    training_image: str | None,
) -> TrainingPreview:
    """Build the redacted preview payload for confirmation and dry runs."""
    assert settings.max_wait is not None  # guaranteed by TrainingSettings validator
    backend = settings.backend
    match backend:
        case TrainingBackend.MODEL_TRAINER:
            source_dir: Path | None = _remote_source_dir()
            spot = settings.spot
            compute_mode = "custom-spot" if spot else "custom-on-demand"
            max_wait_seconds: int | None = settings.max_wait if spot else None
            hyperparameters: dict[str, str] = _build_hyperparameters(settings)
            environment: dict[str, str] = {
                "HF_TOKEN": REDACTED,
                "HF_HUB_DISABLE_TELEMETRY": "1",
            }
            sequence_length: str | None = None
            training_type: str | None = None
            accept_eula: bool | None = None
        case TrainingBackend.SFT_TRAINER:
            source_dir = None
            spot = False
            compute_mode = settings.effective_sft_compute
            max_wait_seconds = settings.max_wait
            hyperparameters = {}
            environment = {}
            sequence_length = sequence_length_bucket(settings.max_seq_length)
            training_type = settings.effective_sft_training_type
            accept_eula = settings.accept_eula_enabled
        case _:
            assert_never(backend)
    return TrainingPreview(
        backend=backend,
        job_name=job_name,
        region=aws.region,
        role_arn=settings.sagemaker_role_arn,
        instance_type=settings.instance_type,
        instance_count=1,
        spot=spot,
        compute_mode=compute_mode,
        max_run_seconds=settings.max_run,
        max_wait_seconds=max_wait_seconds,
        base_model=settings.base_model,
        dataset=settings.dataset,
        dataset_rows=dataset.stats.rows_written,
        approve_count=dataset.stats.approve_count,
        deny_count=dataset.stats.deny_count,
        dataset_sha256=dataset.sha256,
        training_data_uri=locations.training_data_uri,
        output_s3_uri=locations.output_s3_uri,
        checkpoint_s3_uri=locations.checkpoint_s3_uri,
        output_repo=settings.output_repo,
        export_gguf=settings.export_gguf,
        quant=settings.quant,
        hyperparameters=hyperparameters,
        environment=environment,
        training_image=training_image,
        source_files=_list_source_files(source_dir),
        model_package_group=settings.model_package_group,
        warnings=_build_warnings(settings),
        sequence_length=sequence_length,
        training_type=training_type,
        accept_eula=accept_eula,
    )


def build_training_plan(
    settings: TrainingSettings,
    aws: AwsIdentity,
    work_dir: Path,
) -> TrainingPlan:
    """Export the train split and assemble all local data and preview values."""
    dataset = prepare_training_dataset(settings, work_dir)
    job_name = make_job_name(settings.backend)
    locations = build_s3_locations(aws, settings, job_name)
    backend = settings.backend
    match backend:
        case TrainingBackend.MODEL_TRAINER:
            training_image: str | None = resolve_training_image(
                aws.region, settings.instance_type
            )
            source_dir: Path | None = _remote_source_dir()
        case TrainingBackend.SFT_TRAINER:
            training_image = None
            source_dir = None
        case _:
            assert_never(backend)
    preview = build_training_preview(
        settings,
        aws,
        job_name,
        dataset,
        locations,
        training_image,
    )
    return TrainingPlan(
        settings=settings,
        aws=aws,
        job_name=job_name,
        dataset=dataset,
        locations=locations,
        training_image=training_image,
        source_dir=source_dir,
        preview=preview,
    )
