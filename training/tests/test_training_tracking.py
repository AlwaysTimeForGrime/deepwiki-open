"""Tests for Guardian training-run lineage mapping and MLflow integration."""

from __future__ import annotations

from datetime import datetime

from cerberus_training.training.config import TrainingBackend, TrainingSettings
from cerberus_training.training.monitor import JobOutcome
from cerberus_training.training.plan import TrainingPreview
from cerberus_training.training.tracking import (
    build_model_version_request,
    build_training_run_params,
    build_training_run_tags,
    outcome_metrics,
    outcome_tags,
    terminal_run_status,
)


def make_settings(**overrides: object) -> TrainingSettings:
    values: dict[str, object] = {
        "_env_file": None,
        "use_liger_kernel": True,
        "gradient_checkpointing": False,
        "gradient_accumulation_steps": 2,
        "save_steps": 750,
        "dataloader_num_workers": 4,
    }
    values.update(overrides)
    return TrainingSettings(**values)  # type: ignore[arg-type]


def make_preview(**overrides: object) -> TrainingPreview:
    values: dict[str, object] = {
        "backend": TrainingBackend.MODEL_TRAINER,
        "job_name": "guardian-model-trainer-20261231-010203-abc123",
        "region": "us-east-1",
        "role_arn": "arn:aws:iam::123:role/SageMakerRole",
        "instance_type": "ml.g5.xlarge",
        "instance_count": 1,
        "spot": True,
        "compute_mode": "custom-spot",
        "max_run_seconds": 1800,
        "max_wait_seconds": 3600,
        "base_model": "Janat96/guardian-qwen-latin",
        "dataset": "Janat96/guardian-dataset-english",
        "dataset_rows": 5000,
        "approve_count": 2500,
        "deny_count": 2500,
        "dataset_sha256": "sha-abc",
        "dataset_bytes": None,
        "training_data_uri": "s3://bucket/prefix/datasets/train.jsonl",
        "output_s3_uri": "s3://bucket/prefix/output",
        "checkpoint_s3_uri": "s3://bucket/prefix/checkpoints",
        "output_repo": "Janat96/guardian-qwen-latin-sft",
        "output_revision": "runs/guardian-model-trainer-20261231-010203-abc123",
        "estimated_runtime": "10m",
        "estimated_cost": "$0.25",
        "export_gguf": False,
        "quant": "Q4_K_M",
        "hyperparameters": {
            "output_revision": "runs/guardian-model-trainer-20261231-010203-abc123",
            "use_liger_kernel": "true",
            "save_steps": "750",
        },
        "environment": {"HF_TOKEN": "<redacted>", "HF_HUB_DISABLE_TELEMETRY": "1"},
        "training_image": "image",
        "source_files": ("entrypoint.py",),
        "model_package_group": "guardian-sft-models",
        "warnings": (),
        "sequence_length": None,
        "training_type": None,
        "accept_eula": None,
    }
    values.update(overrides)
    return TrainingPreview(**values)  # type: ignore[arg-type]


def test_model_trainer_training_tags_include_explicit_revision_and_dataset() -> None:
    settings = make_settings()
    preview = make_preview()
    tags = build_training_run_tags(
        settings,
        preview,
        "guardian-model-trainer-20261231-010203-abc123--suffix",
    )
    assert tags["guardian.run_type"] == "training"
    assert tags["guardian.backend"] == "model-trainer"
    assert tags["guardian.compute_mode"] == "custom-spot"
    assert tags["guardian.sagemaker_job_name"] == "guardian-model-trainer-20261231-010203-abc123--suffix"
    assert tags["guardian.model_repo"] == "Janat96/guardian-qwen-latin-sft"
    assert tags["guardian.model_revision"] == "runs/guardian-model-trainer-20261231-010203-abc123"
    assert tags["guardian.quant"] == "Q4_K_M"
    assert tags["guardian.base_model"] == "Janat96/guardian-qwen-latin"
    assert tags["guardian.dataset_source"] == "huggingface"
    assert tags["guardian.dataset"] == "Janat96/guardian-dataset-english"
    assert tags["guardian.dataset_split"] == "train"
    assert tags["guardian.dataset_sha256"] == "sha-abc"
    assert tags["guardian.training_status"] == "submitted"
    assert "guardian.dataset_uri" not in tags


def test_s3_dataset_reuse_omits_default_hf_dataset_and_null_fields() -> None:
    settings = make_settings(dataset_s3_uri="s3://bucket/prefix/train.jsonl")
    preview = make_preview(
        dataset="Janat96/guardian-dataset-english",
        dataset_rows=None,
        approve_count=None,
        deny_count=None,
        dataset_sha256=None,
        dataset_bytes=123456,
        training_data_uri="s3://bucket/prefix/train.jsonl",
    )
    tags = build_training_run_tags(settings, preview, "job-s3")
    params = build_training_run_params(settings, preview)
    assert tags["guardian.dataset_source"] == "s3"
    assert tags["guardian.dataset_uri"] == "s3://bucket/prefix/train.jsonl"
    assert "guardian.dataset" not in tags
    assert "guardian.dataset_sha256" not in tags
    assert "guardian.dataset_rows" not in tags
    assert params["dataset_bytes"] == 123456
    assert params["training_data_uri"] == "s3://bucket/prefix/train.jsonl"
    assert "dataset_sha256" not in params


def test_training_params_include_tuning_flags_and_s3_null_semantics() -> None:
    settings = make_settings(
        epochs=2,
        batch_size=16,
        learning_rate=3e-5,
        seed=42,
        use_liger_kernel=True,
        gradient_checkpointing=False,
        gradient_accumulation_steps=2,
        save_steps=750,
        dataloader_num_workers=4,
    )
    preview = make_preview()
    params = build_training_run_params(settings, preview)
    assert params["epochs"] == 2
    assert params["batch_size"] == 16
    assert params["learning_rate"] == 3e-5
    assert params["seed"] == 42
    assert params["use_liger_kernel"] == "true"
    assert params["gradient_checkpointing"] == "false"
    assert params["gradient_accumulation_steps"] == 2
    assert params["save_steps"] == 750
    assert params["dataloader_num_workers"] == 4
    assert params["output_revision"] == preview.output_revision
    assert "dataset_sha256" not in params


def test_sft_trainer_tags_and_model_version_fields() -> None:
    settings = make_settings(
        backend=TrainingBackend.SFT_TRAINER,
        sft_compute="serverless",
        sft_training_type="lora",
    )
    preview = make_preview(
        backend=TrainingBackend.SFT_TRAINER,
        compute_mode="serverless",
        output_repo="Janat96/guardian-qwen-latin-sft",
        output_revision=None,
        sequence_length="2K",
        training_type="lora",
        model_package_group="guardian-sft-models",
        accept_eula=False,
        spot=False,
    )
    tags = build_training_run_tags(settings, preview, "job-sft")
    assert tags["guardian.backend"] == "sft-trainer"
    assert tags["guardian.compute_mode"] == "serverless"
    assert tags["guardian.training_type"] == "lora"
    assert tags["guardian.sequence_length"] == "2K"
    assert tags["guardian.model_package_group"] == "guardian-sft-models"
    assert "guardian.model_repo" not in tags
    assert "guardian.model_revision" not in tags
    assert "guardian.quant" not in tags

    outcome = JobOutcome(
        job_name="job-sft",
        status="Completed",
        billable_seconds=60,
        training_seconds=50,
        failure_reason="",
        output_model_package_arn="arn:aws:sagemaker:us-east-1:123:model-package/guardian-sft-models/1",
    )
    request = build_model_version_request(settings, preview, outcome)
    assert request is not None
    assert request["name"] == "guardian-sft-models"
    assert request["source"] == outcome.output_model_package_arn
    assert request["alias"] == "candidate"
    assert request["tags"]["guardian.model_package_arn"] == outcome.output_model_package_arn


def test_outcome_tags_metrics_and_status_mapping() -> None:
    completed = JobOutcome(
        job_name="job-1",
        status="Completed",
        billable_seconds=90,
        training_seconds=80,
        failure_reason="",
    )
    assert terminal_run_status(completed) == "FINISHED"
    assert outcome_tags(completed)["guardian.training_status"] == "completed"
    assert outcome_metrics(completed)["billable_seconds"] == 90.0
    lookup = make_settings()
    request = build_model_version_request(
        lookup,
        make_preview(),
        completed,
    )
    assert request is not None
    assert request["name"] == "Janat96/guardian-qwen-latin-sft"
    assert (
        request["source"]
        == "https://huggingface.co/Janat96/guardian-qwen-latin-sft/tree/runs/guardian-model-trainer-20261231-010203-abc123"
    )
    assert request["tags"]["guardian.model_revision"] == "runs/guardian-model-trainer-20261231-010203-abc123"

    failed = JobOutcome(
        job_name="job-2",
        status="Failed",
        billable_seconds=10,
        training_seconds=9,
        failure_reason="MaxRuntimeExceeded",
    )
    assert terminal_run_status(failed) == "FAILED"
    assert outcome_tags(failed)["guardian.training_status"] == "failed"
    assert outcome_tags(failed)["guardian.failure_reason"] == "MaxRuntimeExceeded"
    assert build_model_version_request(make_settings(), make_preview(), failed) is None
    stopped = JobOutcome(
        job_name="job-3",
        status="Stopped",
        billable_seconds=10,
        training_seconds=9,
        failure_reason="Stopped",
    )
    assert terminal_run_status(stopped) == "KILLED"
