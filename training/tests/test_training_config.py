"""Tests for training configuration, settings, and naming helpers."""

from __future__ import annotations

from datetime import datetime

import pytest
from pydantic import ValidationError

from cerberus_training.training.config import (
    AWS_PREVIEW_BANNER,
    SUPPORTED_QUANTS,
    TrainingBackend,
    TrainingSettings,
    make_job_name,
    merge_training_settings,
    resolve_hf_token,
    sequence_length_bucket,
    validate_backend_constraints,
)
from cerberus_training.training.diagnostics import Diagnostic, DiagnosticError


def test_training_defaults_are_cost_controlled() -> None:
    settings = TrainingSettings(_env_file=None)
    assert settings.backend is TrainingBackend.MODEL_TRAINER
    assert settings.max_run == 1800
    assert settings.max_wait == 3600
    assert settings.max_rows == 5000
    assert settings.max_seq_length == 1536
    assert settings.instance_type == "ml.g5.xlarge"
    assert settings.spot is True
    assert settings.output_repo == "Janat96/guardian-qwen-latin-sft"
    assert settings.output_revision is None
    assert settings.dataset_s3_uri is None
    assert settings.base_model == "Janat96/guardian-qwen-latin"
    assert settings.completion_only is True
    assert settings.use_liger_kernel is True
    assert settings.gradient_checkpointing is False
    assert settings.gradient_accumulation_steps == 1
    assert settings.save_steps == 1000
    assert settings.dataloader_num_workers == 2
    assert settings.export_gguf is False
    assert settings.quant == "Q4_K_M"
    assert settings.mlflow_enabled is True
    assert settings.mlflow_tracking_uri is None
    assert settings.mlflow_experiment == "guardian-train"
    assert (
        AWS_PREVIEW_BANNER
        == "HERE IS WHAT IS BEING SENT TO AWS FOR INFERENCE, "
        "MAKE SURE YOU DOUBLE CHECK BEFORE HITTING YES"
    )


def test_training_env_and_override(monkeypatch) -> None:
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


def test_region_validation_accepts_real_codes_and_rejects_typos() -> None:
    for region in ("us-east-1", "eu-west-1", "ap-southeast-7", "us-gov-west-1", "us-iso-east-1"):
        assert TrainingSettings(_env_file=None, region=region).region == region
    with pytest.raises(ValidationError, match="region 'east-us-1' is not a valid AWS region code"):
        TrainingSettings(_env_file=None, region="east-us-1")


def test_invalid_max_wait_and_self_overwrite_rejected() -> None:
    with pytest.raises(ValidationError):
        TrainingSettings(_env_file=None, max_run=1800, max_wait=1800)
    with pytest.raises(ValidationError):
        TrainingSettings(_env_file=None, base_model="a/b", output_repo="a/b")


def test_job_name_and_buckets() -> None:
    name = make_job_name(TrainingBackend.MODEL_TRAINER, now=datetime(2026, 12, 18, 1, 2, 3), suffix="abc123")
    assert name == "guardian-model-trainer-20261218-010203-abc123"
    assert len(name) <= 63
    assert sequence_length_bucket(1536) == "2K"
    assert sequence_length_bucket(1024) == "1K"


def test_sft_backend_rejects_gguf() -> None:
    settings = TrainingSettings(_env_file=None, backend=TrainingBackend.SFT_TRAINER, export_gguf=True)
    with pytest.raises(DiagnosticError, match="export-gguf") as excinfo:
        validate_backend_constraints(settings)
    diagnostic = excinfo.value.diagnostic
    assert diagnostic.field == "export_gguf"
    assert any("--export-gguf" in hint for hint in diagnostic.hints)


def test_managed_sft_effective_defaults_and_argument_validation() -> None:
    settings = TrainingSettings(_env_file=None, backend=TrainingBackend.SFT_TRAINER)
    assert settings.effective_sft_compute == "serverless"
    assert settings.effective_sft_training_type == "lora"
    assert settings.accept_eula_enabled is False
    settings = TrainingSettings(
        _env_file=None,
        backend=TrainingBackend.SFT_TRAINER,
        base_model="huggingface-llm-qwen2-5-7b-instruct",
        sft_compute="serverful",
        sft_training_type="full",
        accept_eula=True,
    )
    assert settings.effective_sft_compute == "serverful"
    assert settings.effective_sft_training_type == "full"
    assert settings.accept_eula_enabled is True


def test_managed_sft_rejects_hf_repo_base_model_with_diagnostic() -> None:
    settings = TrainingSettings(
        _env_file=None,
        backend=TrainingBackend.SFT_TRAINER,
        base_model="Janat96/guardian-qwen-latin",
    )
    with pytest.raises(DiagnosticError) as excinfo:
        validate_backend_constraints(settings)
    diagnostic = excinfo.value.diagnostic
    assert diagnostic.field == "base_model"
    assert diagnostic.value == "Janat96/guardian-qwen-latin"
    assert any("--base-model" in hint for hint in diagnostic.hints)
    assert any("model-trainer" in hint for hint in diagnostic.hints)


def test_model_trainer_rejects_sft_only_options_with_diagnostics() -> None:
    cases = [
        ("sft_compute", "serverful", "sft_compute"),
        ("sft_training_type", "lora", "sft_training_type"),
        ("accept_eula", True, "accept_eula"),
    ]
    for field_name, value, expected_field in cases:
        settings = TrainingSettings(_env_file=None, **{field_name: value})
        with pytest.raises(DiagnosticError) as excinfo:
            validate_backend_constraints(settings)
        assert excinfo.value.diagnostic.field == expected_field
        assert excinfo.value.diagnostic.value == value
        assert "sft-trainer" in excinfo.value.diagnostic.summary


def test_sft_model_package_arn_and_accept_eula_arguments() -> None:
    settings = TrainingSettings(
        _env_file=None,
        backend=TrainingBackend.SFT_TRAINER,
        base_model="arn:aws:sagemaker:us-east-1:123456789012:model-package/my-models/3",
        accept_eula=True,
    )
    validate_backend_constraints(settings)
    empty_group = TrainingSettings(
        _env_file=None,
        backend=TrainingBackend.SFT_TRAINER,
        base_model="huggingface-llm-qwen2-5-7b-instruct",
        model_package_group="   ",
    )
    with pytest.raises(DiagnosticError) as excinfo:
        validate_backend_constraints(empty_group)
    assert excinfo.value.diagnostic.field == "model_package_group"
    assert "--model-package-group" in " ".join(excinfo.value.diagnostic.hints)


def test_backend_specific_option_validation_matrix() -> None:
    sft_cases = [
        ("epochs", 2),
        ("learning_rate", 3e-5),
        ("batch_size", 8),
        ("gradient_accumulation_steps", 2),
        ("completion_only", False),
        ("use_liger_kernel", False),
        ("gradient_checkpointing", True),
        ("save_steps", 250),
        ("dataloader_num_workers", 4),
        ("quant", "Q5_K_M"),
        ("output_repo", "org/other-repo"),
        ("output_revision", "runs/custom"),
        ("instance_type", "ml.p5.48xlarge"),
    ]
    for field_name, value in sft_cases:
        settings = TrainingSettings(
            _env_file=None,
            backend=TrainingBackend.SFT_TRAINER,
            base_model="huggingface-llm-qwen2-5-7b-instruct",
            **{field_name: value},
        )
        with pytest.raises(DiagnosticError) as excinfo:
            validate_backend_constraints(settings)
        assert excinfo.value.diagnostic.field == field_name
        assert excinfo.value.diagnostic.value == value
        assert "sft-trainer" in str(excinfo.value)

    model_settings = TrainingSettings(
        _env_file=None,
        backend=TrainingBackend.MODEL_TRAINER,
        model_package_group="custom-sft-group",
    )
    with pytest.raises(DiagnosticError) as excinfo:
        validate_backend_constraints(model_settings)
    assert excinfo.value.diagnostic.field == "model_package_group"

    serverful_group = TrainingSettings(
        _env_file=None,
        backend=TrainingBackend.SFT_TRAINER,
        base_model="huggingface-llm-qwen2-5-7b-instruct",
        sft_compute="serverful",
        model_package_group="custom-sft-group",
    )
    with pytest.raises(DiagnosticError) as excinfo:
        validate_backend_constraints(serverful_group)
    assert excinfo.value.diagnostic.field == "model_package_group"
    assert "serverless" in " ".join(excinfo.value.diagnostic.hints)


def test_s3_bucket_and_prefix_validation() -> None:
    with pytest.raises(ValidationError, match="s3_bucket"):
        TrainingSettings(_env_file=None, s3_bucket="")
    for bad_revision in ("", "   ", "main", "MAIN", "master", "HEAD", "refs/heads/x", "a/../b", "has space"):
        with pytest.raises(ValidationError, match="output_revision"):
            TrainingSettings(_env_file=None, output_revision=bad_revision)
    assert (
        TrainingSettings(_env_file=None, output_revision="/runs/exp-1/").output_revision
        == "runs/exp-1"
    )
    for bad_uri in (
        "",
        "https://bucket/key.jsonl",
        "s3://Bad_Bucket/key.jsonl",
        "s3://my-bucket/",
        "s3://my-bucket/a/../b.jsonl",
        "s3://my-bucket/has space.jsonl",
    ):
        with pytest.raises(ValidationError, match="dataset_s3_uri"):
            TrainingSettings(_env_file=None, dataset_s3_uri=bad_uri)
    reused = TrainingSettings(
        _env_file=None,
        dataset_s3_uri="s3://my-bucket/cache/custom_250k.jsonl",
    )
    assert reused.dataset_s3_uri == "s3://my-bucket/cache/custom_250k.jsonl"
    from cerberus_training.training.config import build_model_trainer_hyperparameters

    assert (
        build_model_trainer_hyperparameters(reused)["dataset_path"]
        == "/opt/ml/input/data/train/custom_250k.jsonl"
    )
    with pytest.raises(ValidationError, match="not a valid S3 bucket name"):
        TrainingSettings(_env_file=None, s3_bucket="Bad_Bucket")
    with pytest.raises(ValidationError, match=".."):
        TrainingSettings(_env_file=None, s3_bucket="my..bucket")
    assert TrainingSettings(_env_file=None, s3_bucket=" my-bucket ").s3_bucket == "my-bucket"
    assert TrainingSettings(_env_file=None, s3_prefix="/a/b/").s3_prefix == "a/b"


def test_argument_validators_report_field_and_supplied_value() -> None:
    with pytest.raises(ValidationError) as excinfo:
        TrainingSettings(_env_file=None, max_seq_length=5)
    text = str(excinfo.value)
    assert "max_seq_length" in text
    with pytest.raises(ValidationError) as excinfo:
        TrainingSettings(_env_file=None, s3_prefix="a/../b")
    assert ".." in str(excinfo.value)
    with pytest.raises(ValidationError) as excinfo:
        TrainingSettings(_env_file=None, sft_compute="invalid")
    assert "sft_compute" in str(excinfo.value)
    with pytest.raises(ValidationError):
        TrainingSettings(_env_file=None, base_model="  ")


def test_diagnostic_rendering_includes_context_and_redacts_secrets() -> None:
    diagnostic = Diagnostic(
        summary="Bad token",
        field="hf_token",
        value="<redacted>",
        expected="valid token",
        reason="401 unauthorized",
        hints=("Set HF_TOKEN",),
        context={"region": "us-east-1", "request_id": "req-1"},
    )
    text = str(diagnostic)
    assert "field: hf_token" in text
    assert "supplied: '<redacted>'" in text
    assert "region: us-east-1" in text
    assert "request_id: req-1" in text
    assert "hint: Set HF_TOKEN" in text
    assert isinstance(DiagnosticError(diagnostic).diagnostic, Diagnostic)


def test_hf_token_from_guardian_env_and_alias(monkeypatch) -> None:
    monkeypatch.delenv("HF_TOKEN", raising=False)
    monkeypatch.setenv("GUARDIAN_HF_TOKEN", "hf_guardian")
    settings = TrainingSettings(_env_file=None)
    assert resolve_hf_token(settings) == "hf_guardian"
    explicit = TrainingSettings(_env_file=None, hf_token="hf_explicit")
    assert resolve_hf_token(explicit) == "hf_explicit"
    assert "hf_explicit" not in repr(explicit)


def test_missing_hf_token_raises(monkeypatch) -> None:
    monkeypatch.delenv("HF_TOKEN", raising=False)
    monkeypatch.delenv("GUARDIAN_HF_TOKEN", raising=False)
    settings = TrainingSettings(_env_file=None)
    assert settings.hf_token is None
    with pytest.raises(ValueError, match="HF_TOKEN is required"):
        resolve_hf_token(settings)


def test_resolve_hf_token_rejects_long_or_malformed_values_safely() -> None:
    secret = "hf_secret_token_that_is_way_too_long_" + "x" * 600
    settings = TrainingSettings(_env_file=None, hf_token=secret)
    with pytest.raises(DiagnosticError) as excinfo:
        resolve_hf_token(settings)
    diagnostic = excinfo.value.diagnostic
    assert diagnostic.field == "hf_token"
    assert diagnostic.value == "<redacted>"
    assert "512" in str(diagnostic)
    assert secret not in str(diagnostic)

    spaced = TrainingSettings(_env_file=None, hf_token="hf_abc def")
    with pytest.raises(DiagnosticError, match="whitespace"):
        resolve_hf_token(spaced)

    padded = TrainingSettings(_env_file=None, hf_token="  hf_abc  ")
    assert resolve_hf_token(padded) == "hf_abc"

    blank = TrainingSettings(_env_file=None, hf_token="   ")
    with pytest.raises(DiagnosticError, match="empty"):
        resolve_hf_token(blank)


def test_invalid_quant_and_sequence_length_rejected() -> None:
    with pytest.raises(ValidationError):
        TrainingSettings(_env_file=None, export_gguf=True, quant="Q3_K_S")
    with pytest.raises(ValidationError):
        TrainingSettings(_env_file=None, max_seq_length=64)
    for quant in SUPPORTED_QUANTS:
        assert TrainingSettings(_env_file=None, export_gguf=True, quant=quant).quant == quant


def test_sequence_length_bucket_bounds() -> None:
    assert sequence_length_bucket(131072) == "128K"
    with pytest.raises(ValueError):
        sequence_length_bucket(131073)


def test_job_name_is_sanitized_and_bounded() -> None:
    name = make_job_name(
        TrainingBackend.SFT_TRAINER,
        now=datetime(2026, 12, 18, 1, 2, 3),
        suffix="bad_suffix/with spaces",
    )
    assert name.startswith("guardian-sft-trainer-20261218-010203-")
    assert all(ch.isalnum() or ch == "-" for ch in name)
    assert len(name) <= 63
    long_name = make_job_name(TrainingBackend.MODEL_TRAINER, suffix="a" * 80)
    assert len(long_name) == 63
