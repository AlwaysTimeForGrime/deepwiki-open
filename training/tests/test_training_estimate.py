"""Unit tests for offline training runtime and cost estimation."""

from __future__ import annotations

from cerberus_training.training.config import TrainingBackend, TrainingSettings
from cerberus_training.training.estimate import estimate_training


def _settings(**overrides: object) -> TrainingSettings:
    values: dict[str, object] = {
        "_env_file": None,
        "backend": TrainingBackend.MODEL_TRAINER,
        "sagemaker_role_arn": "arn:aws:iam::123456789012:role/SageMakerRole",
        "region": "us-east-1",
    }
    values.update(overrides)
    return TrainingSettings(**values)


def test_estimate_matches_50k_g5_xlarge_baseline_order_of_magnitude() -> None:
    estimate = estimate_training(
        _settings(
            instance_type="ml.g5.xlarge",
            batch_size=8,
            use_liger_kernel=False,
            gradient_checkpointing=True,
            spot=True,
            max_run=10800,
        ),
        dataset_rows=50_000,
    )
    assert estimate.runtime_min_seconds is not None
    assert estimate.runtime_max_seconds is not None
    assert 4500 <= estimate.runtime_min_seconds <= 5600
    assert 5000 <= estimate.runtime_max_seconds <= 6000
    assert "spot capacity wait" in estimate.runtime_summary
    assert "Spot est." in estimate.cost_summary
    assert "max-run cap $4.22" in estimate.cost_summary


def test_estimate_shows_speedup_with_liger_no_gc_and_g6e() -> None:
    slow = estimate_training(
        _settings(
            instance_type="ml.g5.2xlarge",
            batch_size=8,
            use_liger_kernel=False,
            gradient_checkpointing=True,
            max_run=28800,
        ),
        dataset_rows=250_000,
    )
    fast = estimate_training(
        _settings(
            instance_type="ml.g6e.xlarge",
            base_model="Janat96/guardian-qwen-32k",
            batch_size=16,
            use_liger_kernel=True,
            gradient_checkpointing=False,
            max_run=28800,
        ),
        dataset_rows=250_000,
    )
    assert slow.runtime_max_seconds is not None
    assert fast.runtime_max_seconds is not None
    assert fast.runtime_max_seconds < slow.runtime_max_seconds * 0.45


def test_estimate_on_demand_and_gguf_overhead() -> None:
    without_gguf = estimate_training(
        _settings(instance_type="ml.g6e.xlarge", spot=False, batch_size=16, max_run=900),
        dataset_rows=1000,
    )
    with_gguf = estimate_training(
        _settings(
            instance_type="ml.g6e.xlarge",
            spot=False,
            batch_size=16,
            export_gguf=True,
            max_run=900,
        ),
        dataset_rows=1000,
    )
    assert "on-demand" in without_gguf.cost_summary
    assert "spot capacity wait" not in without_gguf.runtime_summary
    assert without_gguf.runtime_min_seconds is not None
    assert with_gguf.runtime_min_seconds is not None
    assert with_gguf.runtime_min_seconds - without_gguf.runtime_min_seconds == 480


def test_estimate_handles_serverless_and_unknown_instance() -> None:
    serverless = estimate_training(
        _settings(
            backend=TrainingBackend.SFT_TRAINER,
            base_model="huggingface-llm-qwen2-5-7b-instruct",
            sft_compute="serverless",
        ),
        dataset_rows=5000,
    )
    assert serverless.runtime_min_seconds is None
    assert "serverless" in serverless.runtime_summary
    assert "serverless" in serverless.cost_summary

    unknown = estimate_training(
        _settings(instance_type="ml.p5.48xlarge", spot=False),
        dataset_rows=5000,
    )
    assert unknown.runtime_min_seconds is not None
    assert "rate unavailable" in unknown.cost_summary
