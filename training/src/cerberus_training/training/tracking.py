"""Build MLflow training-run records and external model-version references."""

from __future__ import annotations

import os
from collections.abc import Mapping

from cerberus_training.training.config import TrainingBackend, TrainingSettings
from cerberus_training.training.monitor import JobOutcome
from cerberus_training.training.plan import TrainingPreview


def _bool_text(value: bool) -> str:
    return "true" if value else "false"


def _backend_value(backend: TrainingBackend | str) -> str:
    return backend.value if isinstance(backend, TrainingBackend) else str(backend)


def _local_cpu_enabled() -> bool:
    raw = os.environ.get("GUARDIAN_TRAIN_CPU", "").strip().lower()
    return raw in {"1", "true", "yes", "on"}


def build_training_run_tags(
    settings: TrainingSettings,
    preview: TrainingPreview,
    submitted_job_name: str,
) -> dict[str, str]:
    """Build searchable Guardian training lineage tags from preview metadata."""
    backend = _backend_value(preview.backend)
    tags: dict[str, str] = {
        "guardian.run_type": "training",
        "guardian.backend": backend,
        "guardian.compute_mode": str(preview.compute_mode),
        "guardian.sagemaker_job_name": submitted_job_name,
        "guardian.training_status": "submitted",
        "guardian.base_model": str(preview.base_model),
    }
    if backend == TrainingBackend.MODEL_TRAINER.value:
        tags["guardian.model_repo"] = str(preview.output_repo)
        if preview.output_revision:
            tags["guardian.model_revision"] = str(preview.output_revision)
        tags["guardian.quant"] = str(preview.quant)
    elif backend == TrainingBackend.SFT_TRAINER.value:
        if preview.training_type:
            tags["guardian.training_type"] = str(preview.training_type)
        if preview.sequence_length:
            tags["guardian.sequence_length"] = str(preview.sequence_length)
        tags["guardian.model_package_group"] = str(preview.model_package_group)

    if settings.dataset_s3_uri is not None:
        tags["guardian.dataset_source"] = "s3"
        tags["guardian.dataset_uri"] = settings.dataset_s3_uri
    else:
        tags["guardian.dataset_source"] = "huggingface"
        tags["guardian.dataset"] = str(preview.dataset)
        tags["guardian.dataset_split"] = "train"
        if preview.dataset_rows is not None:
            tags["guardian.dataset_rows"] = str(preview.dataset_rows)
        if preview.dataset_sha256 is not None:
            tags["guardian.dataset_sha256"] = str(preview.dataset_sha256)
        if preview.dataset_bytes is not None:
            tags["guardian.dataset_bytes"] = str(preview.dataset_bytes)

    if _local_cpu_enabled():
        tags["guardian.training_cpu"] = "true"
    return tags


def build_training_run_params(
    settings: TrainingSettings,
    preview: TrainingPreview,
) -> dict[str, object]:
    """Build immutable run-defining params for a training run."""
    backend = _backend_value(preview.backend)
    params: dict[str, object] = {
        "backend": backend,
        "base_model": preview.base_model,
        "instance_type": preview.instance_type,
        "instance_count": preview.instance_count,
        "spot": _bool_text(preview.spot),
        "max_run": preview.max_run_seconds,
        "max_wait": preview.max_wait_seconds,
        "epochs": settings.epochs,
        "learning_rate": settings.learning_rate,
        "batch_size": settings.batch_size,
        "gradient_accumulation_steps": settings.gradient_accumulation_steps,
        "max_seq_length": settings.max_seq_length,
        "seed": settings.seed,
        "completion_only": _bool_text(settings.completion_only),
        "use_liger_kernel": _bool_text(settings.use_liger_kernel),
        "gradient_checkpointing": _bool_text(settings.gradient_checkpointing),
        "save_steps": settings.save_steps,
        "dataloader_num_workers": settings.dataloader_num_workers,
        "export_gguf": _bool_text(settings.export_gguf),
        "quant": preview.quant,
        "dataset_sha256": None,
        "training_data_uri": preview.training_data_uri,
    }
    if backend == TrainingBackend.MODEL_TRAINER.value:
        params["output_repo"] = preview.output_repo
        params["output_revision"] = preview.output_revision
    elif backend == TrainingBackend.SFT_TRAINER.value:
        params["compute_mode"] = preview.compute_mode
        params["training_type"] = preview.training_type
        params["sequence_length"] = preview.sequence_length
        params["model_package_group"] = preview.model_package_group
        params["accept_eula"] = (
            None if preview.accept_eula is None else _bool_text(preview.accept_eula)
        )
    if preview.dataset_bytes is not None:
        params["dataset_bytes"] = preview.dataset_bytes
    if _local_cpu_enabled():
        params["train_cpu"] = "true"
    return {key: value for key, value in params.items() if value is not None}


def outcome_tags(outcome: JobOutcome) -> dict[str, str]:
    """Build terminal/update tags from one SageMaker job outcome."""
    tags = {
        "guardian.training_status": outcome.status.lower(),
    }
    if outcome.failure_reason:
        tags["guardian.failure_reason"] = outcome.failure_reason[:1000]
    if outcome.output_model_package_arn:
        tags["guardian.model_package_arn"] = outcome.output_model_package_arn
    return tags


def outcome_metrics(outcome: JobOutcome) -> dict[str, float]:
    """Build training timing metrics from one SageMaker job outcome."""
    return {
        "billable_seconds": float(outcome.billable_seconds),
        "training_seconds": float(outcome.training_seconds),
    }


def terminal_run_status(outcome: JobOutcome) -> str:
    """Map SageMaker job status onto an MLflow terminal run status."""
    if outcome.status == "Completed":
        return "FINISHED"
    if outcome.status == "Stopped":
        return "KILLED"
    return "FAILED"


def build_model_version_request(
    settings: TrainingSettings,
    preview: TrainingPreview,
    outcome: JobOutcome,
) -> dict[str, object] | None:
    """Build external-reference model-version kwargs for a completed job."""
    del settings
    if outcome.status != "Completed":
        return None
    backend = _backend_value(preview.backend)
    if backend == TrainingBackend.MODEL_TRAINER.value:
        revision = preview.output_revision
        source = (
            f"https://huggingface.co/{preview.output_repo}/tree/{revision}"
            if revision
            else f"https://huggingface.co/{preview.output_repo}"
        )
        tags = {
            "guardian.model_repo": str(preview.output_repo),
            "guardian.quant": str(preview.quant),
            "guardian.base_model": str(preview.base_model),
        }
        if revision:
            tags["guardian.model_revision"] = str(revision)
        return {
            "name": str(preview.output_repo),
            "source": source,
            "alias": "candidate",
            "tags": tags,
        }
    if backend == TrainingBackend.SFT_TRAINER.value:
        arn = outcome.output_model_package_arn
        if not arn:
            return None
        tags = {
            "guardian.model_package_arn": arn,
            "guardian.model_package_group": str(preview.model_package_group),
        }
        if preview.training_type:
            tags["guardian.training_type"] = str(preview.training_type)
        if preview.sequence_length:
            tags["guardian.sequence_length"] = str(preview.sequence_length)
        return {
            "name": str(preview.model_package_group),
            "source": arn,
            "alias": "candidate",
            "tags": tags,
        }
    return None
