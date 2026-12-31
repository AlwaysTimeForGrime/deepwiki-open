"""S3 layout, preview payload, and full training plan construction."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import assert_never

from sagemaker.core import image_uris

from cerberus_training.training.config import (
    TrainingBackend,
    TrainingSettings,
    build_model_trainer_hyperparameters,
    make_job_name,
    sequence_length_bucket,
)
from cerberus_training.training.dataset import PreparedDataset, prepare_training_dataset
from cerberus_training.training.estimate import TrainingEstimate, estimate_training
from cerberus_training.training.preflight import AwsIdentity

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
    dataset_rows: int | None
    approve_count: int | None
    deny_count: int | None
    dataset_sha256: str | None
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
    output_revision: str | None = None
    dataset_bytes: int | None = None
    estimated_runtime: str | None = None
    estimated_cost: str | None = None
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
            "dataset_bytes": self.dataset_bytes,
            "training_data_uri": self.training_data_uri,
            "output_s3_uri": self.output_s3_uri,
            "checkpoint_s3_uri": self.checkpoint_s3_uri,
            "output_repo": self.output_repo,
            "output_revision": self.output_revision,
            "estimated_runtime": self.estimated_runtime,
            "estimated_cost": self.estimated_cost,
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
    dataset: PreparedDataset | None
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
        training_data_uri=(
            settings.dataset_s3_uri or f"{base}/datasets/train.jsonl"
        ),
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


def _build_warnings(
    settings: TrainingSettings,
    estimate: TrainingEstimate,
) -> tuple[str, ...]:
    warnings: list[str] = []
    if settings.max_rows == 0 and settings.dataset_s3_uri is None:
        warnings.append(
            "max_rows is 0: exporting all rows may exceed the "
            "max_run/max_wait limits."
        )
    if (
        estimate.runtime_max_seconds is not None
        and estimate.runtime_max_seconds > settings.max_run
    ):
        warnings.append(
            "estimated runtime "
            f"({estimate.runtime_summary}) may exceed max_run ({settings.max_run}s)."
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
    dataset: PreparedDataset | None,
    locations: S3Locations,
    training_image: str | None,
    *,
    dataset_bytes: int | None = None,
) -> TrainingPreview:
    """Build the redacted preview payload for confirmation and dry runs."""
    assert settings.max_wait is not None  # guaranteed by TrainingSettings validator
    dataset_rows = dataset.stats.rows_written if dataset is not None else None
    estimate = estimate_training(
        settings,
        dataset_rows=dataset_rows,
        dataset_bytes=dataset_bytes,
    )
    backend = settings.backend
    match backend:
        case TrainingBackend.MODEL_TRAINER:
            source_dir: Path | None = _remote_source_dir()
            spot = settings.spot
            compute_mode = "custom-spot" if spot else "custom-on-demand"
            max_wait_seconds: int | None = settings.max_wait if spot else None
            output_revision: str | None = (
                settings.output_revision or f"runs/{job_name}"
            )
            hyperparameters: dict[str, str] = build_model_trainer_hyperparameters(
                settings,
                default_revision=output_revision,
            )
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
            output_revision = None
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
        dataset_rows=dataset_rows,
        approve_count=dataset.stats.approve_count if dataset is not None else None,
        deny_count=dataset.stats.deny_count if dataset is not None else None,
        dataset_sha256=dataset.sha256 if dataset is not None else None,
        dataset_bytes=dataset_bytes,
        training_data_uri=locations.training_data_uri,
        output_s3_uri=locations.output_s3_uri,
        checkpoint_s3_uri=locations.checkpoint_s3_uri,
        output_repo=settings.output_repo,
        output_revision=output_revision,
        estimated_runtime=estimate.runtime_summary,
        estimated_cost=estimate.cost_summary,
        export_gguf=settings.export_gguf,
        quant=settings.quant,
        hyperparameters=hyperparameters,
        environment=environment,
        training_image=training_image,
        source_files=_list_source_files(source_dir),
        model_package_group=settings.model_package_group,
        warnings=_build_warnings(settings, estimate),
        sequence_length=sequence_length,
        training_type=training_type,
        accept_eula=accept_eula,
    )


def build_training_plan(
    settings: TrainingSettings,
    aws: AwsIdentity,
    work_dir: Path,
    *,
    s3_dataset_bytes: int | None = None,
) -> TrainingPlan:
    """Export the train split (unless reusing S3) and assemble the local plan."""
    dataset: PreparedDataset | None = (
        None
        if settings.dataset_s3_uri is not None
        else prepare_training_dataset(settings, work_dir)
    )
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
        dataset_bytes=s3_dataset_bytes,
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
