"""Tests for Rich presentation helpers."""

from dataclasses import replace
from pathlib import Path

from rich.console import Console

from cerberus_training.training.config import AWS_PREVIEW_BANNER, TrainingBackend
from cerberus_training.training.monitor import JobOutcome
from cerberus_training.training.plan import TrainingPreview
from cerberus_training.ui import (
    build_summary_table,
    make_row_progress,
    render_error,
    render_export_summary,
    render_job_link,
    render_summary,
    render_training_confirmation_banner,
    render_training_preview,
    render_training_summary,
)


def summary() -> dict[str, object]:
    return {
        "n": 10,
        "excluded_too_long": 2,
        "excluded_invalid": 1,
        "invalid": 0,
        "accuracy": 0.7,
        "balanced_accuracy": 0.71,
        "f1_deny": 0.66,
        "false_approve_rate": 0.2,
        "false_deny_rate": 0.3,
        "latency_ms": {"p50": 120.0, "max": 250.0},
    }


def test_summary_table_contains_core_metrics() -> None:
    """The summary table includes core metrics and latency."""
    console = Console(record=True, width=100)
    table = build_summary_table(summary())
    console.print(table)
    text = console.export_text()
    for expected in (
        "accuracy",
        "balanced accuracy",
        "F1 (deny)",
        "false-approve",
        "false-deny",
        "latency p50 / max",
    ):
        assert expected in text


def test_summary_renders_paths() -> None:
    """Summary rendering prints output file locations."""
    console = Console(record=True, width=100)
    render_summary(console, summary(), Path("results/run"))
    text = console.export_text()
    assert "summary.json" in text
    assert "rows.jsonl" in text


def test_error_panel_contains_message() -> None:
    """Error rendering includes the provided message."""
    console = Console(record=True, width=100)
    render_error(console, "something broke")
    assert "something broke" in console.export_text()


def test_export_summary_contains_counts_and_format() -> None:
    """Export summary reports counts, split, format, and output."""
    console = Console(record=True, width=120)
    render_export_summary(
        console,
        rows_written=10,
        skipped_invalid=2,
        total_rows=12,
        split="train",
        output_format="messages",
        output=Path("train.jsonl"),
        approve_count=5,
        deny_count=5,
    )
    text = console.export_text()
    for expected in (
        "Training dataset export",
        "10",
        "5 / 5",
        "2",
        "train",
        "messages",
        "train.jsonl",
    ):
        assert expected in text


def test_progress_advances() -> None:
    """Row progress can be advanced against its total."""
    console = Console(record=True, width=100)
    progress = make_row_progress(console, 2)
    task_id = progress.task_ids[0]
    with progress:
        progress.update(task_id, advance=1)
        progress.update(task_id, advance=1)
    assert progress.tasks[0].completed == 2


def training_preview() -> TrainingPreview:
    return TrainingPreview(
        backend=TrainingBackend.MODEL_TRAINER,
        job_name="guardian-model-trainer-20261218-010203-abc123",
        region="us-east-1",
        role_arn="arn:aws:iam::123456789012:role/SageMakerRole",
        instance_type="ml.g5.xlarge",
        instance_count=1,
        spot=True,
        compute_mode="custom-spot",
        max_run_seconds=1800,
        max_wait_seconds=3600,
        base_model="Janat96/guardian-qwen-latin",
        dataset="Janat96/guardian-dataset-english",
        dataset_rows=40,
        approve_count=20,
        deny_count=20,
        dataset_sha256="ab" * 32,
        training_data_uri=(
            "s3://my-bucket/guardian/training/guardian-model-trainer-20261218-010203-abc123"
            "/datasets/train.jsonl"
        ),
        output_s3_uri=(
            "s3://my-bucket/guardian/training/guardian-model-trainer-20261218-010203-abc123"
            "/output"
        ),
        checkpoint_s3_uri=(
            "s3://my-bucket/guardian/training/guardian-model-trainer-20261218-010203-abc123"
            "/checkpoints"
        ),
        output_repo="Janat96/guardian-qwen-latin-sft",
        output_revision="runs/guardian-model-trainer-20261218-010203-abc123",
        estimated_runtime="~4m–5m (+ spot capacity wait)",
        estimated_cost="~$0.03–$0.05 Spot est. (on-demand ~$0.09–$0.12; max-run cap $0.70)",
        export_gguf=True,
        quant="Q4_K_M",
        hyperparameters={
            "model_id": "Janat96/guardian-qwen-latin",
            "output_repo": "Janat96/guardian-qwen-latin-sft",
            "epochs": "1",
            "learning_rate": "2e-05",
            "batch_size": "16",
            "max_seq_length": "1536",
            "completion_only": "true",
            "export_gguf": "true",
            "quant": "Q4_K_M",
            "seed": "2026",
        },
        environment={
            "HF_TOKEN": "<redacted>",
            "HF_HUB_DISABLE_TELEMETRY": "1",
        },
        training_image=(
            "123456789012.dkr.ecr.us-east-1.amazonaws.com/huggingface-pytorch-training:test"
        ),
        source_files=("entrypoint.py", "requirements.txt"),
        model_package_group="guardian-sft-models",
        warnings=("max_rows is 0: all rows will be exported and may exceed the run limit.",),
        sequence_length=None,
    )


def test_training_preview_renders_all_fields_and_warnings() -> None:
    """Training preview shows cost limits, URIs, hyperparameters, and redaction."""
    console = Console(record=True, width=160)
    render_training_preview(console, training_preview())
    text = console.export_text()
    for expected in (
        "SageMaker training submission preview",
        "model-trainer",
        "Base job name",
        "guardian-model-trainer-20261218-010203-abc123",
        "us-east-1",
        "arn:aws:iam::123456789012:role/SageMakerRole",
        "ml.g5.xlarge",
        "Spot",
        "True (default)",
        "30m (1,800s)",
        "Janat96/guardian-qwen-latin",
        "Janat96/guardian-dataset-english",
        "40",
        "20",
        "ab" * 32,
        "s3://my-bucket/guardian/training/guardian-model-trainer-20261218-010203-abc123/datasets/train.jsonl",
        "s3://my-bucket/guardian/training/guardian-model-trainer-20261218-010203-abc123/output",
        "s3://my-bucket/guardian/training/guardian-model-trainer-20261218-010203-abc123/checkpoints",
        "Janat96/guardian-qwen-latin-sft",
        "runs/guardian-model-trainer-20261218-010203-abc123",
        "Estimated time",
        "~4m–5m (+ spot capacity wait)",
        "Estimated cost",
        "~$0.03–$0.05 Spot est. (on-demand ~$0.09–$0.12; max-run cap $0.70)",
        "Q4_K_M",
        "model_id=Janat96/guardian-qwen-latin",
        "learning_rate=2e-05",
        "completion_only=true",
        "<redacted>",
        "HF_TOKEN=<redacted>",
        "HF_HUB_DISABLE_TELEMETRY=1",
        "huggingface-pytorch-training:test",
        "entrypoint.py",
        "requirements.txt",
        "guardian-sft-models",
        "max_rows is 0: all rows will be exported and may exceed the run limit.",
    ):
        assert expected in text
    assert "hf_super_secret_raw_token" not in text


def test_training_preview_on_demand_model_trainer_hides_max_wait() -> None:
    preview = replace(
        training_preview(),
        spot=False,
        compute_mode="custom-on-demand",
        max_wait_seconds=None,
    )
    console = Console(record=True, width=160)
    render_training_preview(console, preview)
    text = console.export_text()
    assert "custom-on-demand" in text
    assert "False (on-demand)" in text
    assert "(not used — on-demand)" in text


def test_training_preview_sft_backend_omits_custom_fields_and_shows_sequence() -> None:
    preview = replace(
        training_preview(),
        backend=TrainingBackend.SFT_TRAINER,
        base_model="huggingface-llm-qwen2-5-7b-instruct",
        spot=False,
        compute_mode="serverless",
        environment={},
        hyperparameters={},
        training_image=None,
        source_files=(),
        model_package_group="guardian-sft-models",
        sequence_length="2K",
        training_type="lora",
        accept_eula=True,
    )
    console = Console(record=True, width=160)
    render_training_preview(console, preview)
    text = console.export_text()
    for expected in (
        "sft-trainer",
        "Base job name",
        "serverless",
        "Spot",
        "False",
        "Training type",
        "lora",
        "Accept EULA",
        "True",
        "Sequence length",
        "2K",
        "guardian-sft-models",
        "huggingface-llm-qwen2-5-7b-instruct",
        "us-east-1",
        "arn:aws:iam::123456789012:role/SageMakerRole",
        "30m (1,800s)",
        "1h (3,600s)",
        "Janat96/guardian-dataset-english",
        "s3://my-bucket/guardian/training/guardian-model-trainer-20261218-010203-abc123/datasets/train.jsonl",
        "s3://my-bucket/guardian/training/guardian-model-trainer-20261218-010203-abc123/output",
    ):
        assert expected in text
    for omitted in (
        "HF_TOKEN",
        "Hyperparameters",
        "Environment",
        "Output repo",
        "Export GGUF",
        "Quant",
        "Training image",
        "Source files",
        "Checkpoint S3 URI",
        "model_id=",
    ):
        assert omitted not in text


def test_training_preview_masks_raw_environment_secrets() -> None:
    """Even a raw environment token passed to the renderer is masked."""
    preview = replace(training_preview(), environment={"HF_TOKEN": "hf_raw_leaked_token"})
    console = Console(record=True, width=160)
    render_training_preview(console, preview)
    text = console.export_text()
    assert "HF_TOKEN=<redacted>" in text
    assert "hf_raw_leaked_token" not in text


def test_training_confirmation_banner_contains_exact_warning() -> None:
    """Confirmation banner renders the exact AWS preview warning phrase."""
    console = Console(record=True, width=140)
    render_training_confirmation_banner(console)
    text = console.export_text()
    assert AWS_PREVIEW_BANNER in text


def test_render_job_link_shows_console_url() -> None:
    """Job link rendering includes the full SageMaker console URL."""
    url = (
        "https://us-east-1.console.aws.amazon.com/sagemaker/home"
        "?region=us-east-1#/jobs/guardian-model-trainer-20261218-010203-abc123"
    )
    console = Console(record=True, width=160)
    render_job_link(console, url)
    assert url in console.export_text()


def test_training_summary_completed_model_trainer_shows_eval_command() -> None:
    """Completed custom job summary shows costs, limits, output repo, and eval command."""
    outcome = JobOutcome(
        job_name="guardian-model-trainer-20261218-010203-abc123",
        status="Completed",
        billable_seconds=300,
        training_seconds=290,
        failure_reason="",
    )
    console = Console(record=True, width=160)
    render_training_summary(
        console,
        outcome,
        max_run_seconds=1800,
        backend=TrainingBackend.MODEL_TRAINER,
        output_repo="Janat96/guardian-qwen-latin-sft",
        quant="Q4_K_M",
    )
    text = console.export_text()
    for expected in (
        "Completed",
        "billable",
        "5m (300s)",
        "training",
        "290s",
        "30m (1,800s)",
        "model-trainer",
        "Janat96/guardian-qwen-latin-sft",
        "uv run --project training guardian-eval --model-repo Janat96/guardian-qwen-latin-sft:Q4_K_M",
    ):
        assert expected in text


def test_training_summary_sft_trainer_shows_model_package_arn() -> None:
    """Managed SFT job summary shows the model package ARN and backend."""
    outcome = JobOutcome(
        job_name="guardian-sft-trainer-20261218-010203-abc123",
        status="Completed",
        billable_seconds=600,
        training_seconds=590,
        failure_reason="",
        output_model_package_arn=(
            "arn:aws:sagemaker:us-east-1:123456789012:model-package/guardian/1"
        ),
    )
    console = Console(record=True, width=160)
    render_training_summary(
        console,
        outcome,
        max_run_seconds=1800,
        backend=TrainingBackend.SFT_TRAINER,
        model_package_arn=outcome.output_model_package_arn or None,
    )
    text = console.export_text()
    assert "sft-trainer" in text
    assert "10m (600s)" in text
    assert "arn:aws:sagemaker:us-east-1:123456789012:model-package/guardian/1" in text
    assert "guardian-eval --model-repo" not in text


def test_training_summary_failed_job_shows_failure_reason_and_no_eval_command() -> None:
    """Failed job summary includes the failure reason and omits the eval command."""
    outcome = JobOutcome(
        job_name="guardian-model-trainer-20261218-010203-abc123",
        status="Failed",
        billable_seconds=75,
        training_seconds=70,
        failure_reason="MaxRuntimeExceeded: job hit max_run",
    )
    console = Console(record=True, width=160)
    render_training_summary(
        console,
        outcome,
        max_run_seconds=1800,
        backend=TrainingBackend.MODEL_TRAINER,
        output_repo="Janat96/guardian-qwen-latin-sft",
        quant="Q4_K_M",
    )
    text = console.export_text()
    assert "Failed" in text
    assert "MaxRuntimeExceeded: job hit max_run" in text
    assert "guardian-eval --model-repo" not in text


def test_training_summary_preserves_bracketed_failure_reason() -> None:
    """Bracketed failure reasons render verbatim, not as Rich markup."""
    reason = "[E100] MaxRuntimeExceeded [rank0] [bold]not styled[/bold]"
    outcome = JobOutcome(
        job_name="guardian-model-trainer-20261218-010203-abc123",
        status="Failed",
        billable_seconds=75,
        training_seconds=70,
        failure_reason=reason,
    )
    console = Console(record=True, width=160, markup=True)
    render_training_summary(
        console,
        outcome,
        max_run_seconds=1800,
        backend=TrainingBackend.MODEL_TRAINER,
    )
    text = console.export_text()
    assert reason in text


def test_training_summary_stopped_job_shows_failure_reason() -> None:
    """Stopped job summary surfaces the stop/failure reason."""
    outcome = JobOutcome(
        job_name="guardian-model-trainer-20261218-010203-abc123",
        status="Stopped",
        billable_seconds=40,
        training_seconds=35,
        failure_reason="Stopped by user",
    )
    console = Console(record=True, width=160)
    render_training_summary(
        console,
        outcome,
        max_run_seconds=1800,
        backend=TrainingBackend.MODEL_TRAINER,
    )
    text = console.export_text()
    assert "Stopped" in text
    assert "Stopped by user" in text
