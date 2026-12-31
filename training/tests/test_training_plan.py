"""Offline tests for training dataset preparation, S3 layout, and preview plan."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from cerberus_training.export import ExportFormat, ExportStats
from cerberus_training.training import dataset as dataset_module
from cerberus_training.training import plan as plan_module
from cerberus_training.training.config import TrainingBackend, TrainingSettings
from cerberus_training.training.dataset import PreparedDataset, prepare_training_dataset
from cerberus_training.training.plan import (
    S3Locations,
    TrainingPreview,
    build_s3_locations,
    build_training_plan,
    build_training_preview,
    resolve_training_image,
)
from cerberus_training.training.preflight import AwsIdentity

PAYLOAD = '{"messages": [{"role": "user", "content": "hi"}]}\n'


class FakeDataset:
    def __init__(self, rows: list[dict[str, str]]) -> None:
        self.rows = rows

    def __len__(self) -> int:
        return len(self.rows)

    def __getitem__(self, index: int) -> dict[str, str]:
        return self.rows[index]


def make_settings(**overrides: object) -> TrainingSettings:
    values: dict[str, object] = {
        "_env_file": None,
        "sagemaker_role_arn": "arn:aws:iam::123456789012:role/SageMakerRole",
        "region": "us-east-1",
        "hf_token": "hf_raw_secret_token",
    }
    values.update(overrides)
    return TrainingSettings(**values)


def make_aws() -> AwsIdentity:
    return AwsIdentity(
        account_id="123456789012",
        region="us-east-1",
        caller_arn="arn:aws:iam::123456789012:user/tester",
        bucket="my-bucket",
    )


def make_prepared(tmp_path: Path) -> PreparedDataset:
    path = tmp_path / "train.jsonl"
    path.write_text(PAYLOAD, encoding="utf-8", newline="\n")
    return PreparedDataset(
        path=path,
        stats=ExportStats(
            rows_written=40,
            skipped_invalid=2,
            total_rows=50,
            output=path,
            format=ExportFormat.MESSAGES,
            split="train",
            approve_count=20,
            deny_count=20,
        ),
        sha256="a" * 64,
    )


def test_prepare_training_dataset_uses_train_split_and_messages(monkeypatch, tmp_path) -> None:
    loaded_calls: list[tuple[str, str]] = []
    export_calls: list[dict[str, object]] = []
    fake_dataset = FakeDataset([{"label": "approve"}])

    def fake_load(dataset_id: str, split: str) -> FakeDataset:
        loaded_calls.append((dataset_id, split))
        if split != "train":
            raise AssertionError(f"unexpected split loaded: {split}")
        return fake_dataset

    def fake_export(dataset, *, output: Path, **kwargs) -> ExportStats:
        export_calls.append({"dataset": dataset, "output": output, **kwargs})
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(PAYLOAD, encoding="utf-8", newline="\n")
        return ExportStats(
            rows_written=1,
            skipped_invalid=0,
            total_rows=1,
            output=output,
            format=kwargs["fmt"],
            split=kwargs["split"],
            approve_count=1,
            deny_count=0,
        )

    monkeypatch.setattr(dataset_module, "load_training_dataset", fake_load)
    monkeypatch.setattr(dataset_module, "export_training_dataset", fake_export)

    settings = make_settings(max_rows=250, seed=99)
    work_dir = tmp_path / "work"
    prepared = prepare_training_dataset(settings, work_dir)

    assert loaded_calls == [("Janat96/guardian-dataset-english", "train")]
    assert len(export_calls) == 1
    call = export_calls[0]
    assert call["dataset"] is fake_dataset
    assert call["output"] == work_dir / "train.jsonl"
    assert call["fmt"] is ExportFormat.MESSAGES
    assert call["split"] == "train"
    assert call["max_rows"] == 250
    assert call["seed"] == 99
    assert prepared.path == work_dir / "train.jsonl"
    assert prepared.stats.rows_written == 1
    assert prepared.stats.split == "train"
    assert prepared.sha256 == hashlib.sha256(PAYLOAD.encode()).hexdigest()


def test_prepare_training_dataset_sha256_is_deterministic(monkeypatch, tmp_path) -> None:
    fake_dataset = FakeDataset([{"label": "approve"}])

    def fake_load(dataset_id: str, split: str) -> FakeDataset:
        assert split == "train"
        return fake_dataset

    def fake_export(dataset, *, output: Path, fmt, split, max_rows, seed) -> ExportStats:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(PAYLOAD.encode("utf-8"))
        return ExportStats(
            rows_written=1,
            skipped_invalid=0,
            total_rows=1,
            output=output,
            format=fmt,
            split=split,
            approve_count=1,
            deny_count=0,
        )

    monkeypatch.setattr(dataset_module, "load_training_dataset", fake_load)
    monkeypatch.setattr(dataset_module, "export_training_dataset", fake_export)

    settings = make_settings()
    first = prepare_training_dataset(settings, tmp_path / "one")
    second = prepare_training_dataset(settings, tmp_path / "two")
    assert first.sha256 == second.sha256
    assert first.sha256 == hashlib.sha256(PAYLOAD.encode("utf-8")).hexdigest()
    assert len(first.sha256) == 64


def test_build_s3_locations_exact_uris() -> None:
    aws = make_aws()
    settings = make_settings()
    locations = build_s3_locations(aws, settings, "guardian-job-1")
    assert locations == S3Locations(
        bucket="my-bucket",
        prefix="guardian/training",
        training_data_uri="s3://my-bucket/guardian/training/guardian-job-1/datasets/train.jsonl",
        output_s3_uri="s3://my-bucket/guardian/training/guardian-job-1/output",
        checkpoint_s3_uri="s3://my-bucket/guardian/training/guardian-job-1/checkpoints",
    )

    custom = make_settings(s3_prefix="/custom/prefix/")
    custom_locations = build_s3_locations(aws, custom, "job-2")
    assert custom_locations.prefix == "custom/prefix"
    assert custom_locations.training_data_uri == (
        "s3://my-bucket/custom/prefix/job-2/datasets/train.jsonl"
    )
    assert custom_locations.output_s3_uri == "s3://my-bucket/custom/prefix/job-2/output"
    assert custom_locations.checkpoint_s3_uri == (
        "s3://my-bucket/custom/prefix/job-2/checkpoints"
    )


def test_resolve_training_image_calls_retrieve_with_pinned_args(monkeypatch) -> None:
    calls: list[dict[str, object]] = []

    def fake_retrieve(**kwargs) -> str:
        calls.append(kwargs)
        return "123456789012.dkr.ecr.us-east-1.amazonaws.com/hf-training:test"

    monkeypatch.setattr(plan_module.image_uris, "retrieve", fake_retrieve)
    image = resolve_training_image("us-east-1", "ml.g5.xlarge")
    assert image == "123456789012.dkr.ecr.us-east-1.amazonaws.com/hf-training:test"
    assert calls == [
        {
            "framework": "huggingface",
            "region": "us-east-1",
            "version": "5.3.0",
            "py_version": "py312",
            "instance_type": "ml.g5.xlarge",
            "image_scope": "training",
            "base_framework_version": "pytorch2.9.0",
        }
    ]


def test_build_training_preview_fields_spot_redaction_and_hyperparameters(tmp_path) -> None:
    settings = make_settings(hf_token="hf_raw_secret_token")
    aws = make_aws()
    prepared = make_prepared(tmp_path)
    locations = build_s3_locations(aws, settings, "guardian-job-1")

    preview = build_training_preview(
        settings,
        aws,
        "guardian-job-1",
        prepared,
        locations,
        "training-image-uri",
    )

    assert preview.backend == TrainingBackend.MODEL_TRAINER
    assert preview.job_name == "guardian-job-1"
    assert preview.region == "us-east-1"
    assert preview.role_arn == settings.sagemaker_role_arn
    assert preview.instance_type == "ml.g5.xlarge"
    assert preview.instance_count == 1
    assert preview.spot is True
    assert preview.max_run_seconds == 1800
    assert preview.max_wait_seconds == 3600
    assert preview.base_model == settings.base_model
    assert preview.dataset == settings.dataset
    assert preview.dataset_rows == 40
    assert preview.approve_count == 20
    assert preview.deny_count == 20
    assert preview.dataset_sha256 == "a" * 64
    assert preview.training_data_uri == locations.training_data_uri
    assert preview.output_s3_uri == locations.output_s3_uri
    assert preview.checkpoint_s3_uri == locations.checkpoint_s3_uri
    assert preview.output_repo == settings.output_repo
    assert preview.output_revision == "runs/guardian-job-1"
    assert preview.estimated_runtime is not None
    assert "Spot" in preview.estimated_runtime or "spot" in preview.estimated_runtime
    assert preview.estimated_cost is not None
    assert "$" in preview.estimated_cost
    assert preview.export_gguf is False
    assert preview.quant == "Q4_K_M"
    assert preview.training_image == "training-image-uri"
    assert isinstance(preview.source_files, tuple)
    assert preview.model_package_group == "guardian-sft-models"
    assert preview.warnings == ()
    assert preview.sequence_length is None
    assert preview.environment == {
        "HF_TOKEN": "<redacted>",
        "HF_HUB_DISABLE_TELEMETRY": "1",
    }
    assert preview.hyperparameters == {
        "model_id": "Janat96/guardian-qwen-latin",
        "output_repo": "Janat96/guardian-qwen-latin-sft",
        "epochs": "1",
        "learning_rate": "2e-05",
        "batch_size": "4",
        "gradient_accumulation_steps": "1",
        "max_seq_length": "1536",
        "completion_only": "true",
        "use_liger_kernel": "true",
        "gradient_checkpointing": "false",
        "save_steps": "1000",
        "dataloader_num_workers": "2",
        "export_gguf": "false",
        "quant": "Q4_K_M",
        "seed": "2026",
        "output_revision": "runs/guardian-job-1",
    }

    payload = preview.to_dict()
    assert payload["backend"] == "model-trainer"
    assert payload["spot"] is True
    assert payload["environment"] == {
        "HF_TOKEN": "<redacted>",
        "HF_HUB_DISABLE_TELEMETRY": "1",
    }
    assert payload["sequence_length"] is None
    assert payload["estimated_runtime"] == preview.estimated_runtime
    assert payload["estimated_cost"] == preview.estimated_cost
    assert payload["training_data_uri"] == locations.training_data_uri
    assert "hf_raw_secret_token" not in json.dumps(payload)
    assert "hf_raw_secret_token" not in repr(preview)


def test_build_training_preview_custom_hyperparameters(tmp_path) -> None:
    settings = make_settings(
        epochs=3,
        learning_rate=3e-4,
        batch_size=8,
        gradient_accumulation_steps=2,
        max_seq_length=2048,
        completion_only=False,
        use_liger_kernel=False,
        gradient_checkpointing=True,
        save_steps=250,
        dataloader_num_workers=4,
        export_gguf=True,
        quant="Q8_0",
        seed=7,
    )
    aws = make_aws()
    prepared = make_prepared(tmp_path)
    locations = build_s3_locations(aws, settings, "job-gguf")

    preview = build_training_preview(
        settings, aws, "job-gguf", prepared, locations, "training-image-uri"
    )

    assert preview.export_gguf is True
    assert preview.quant == "Q8_0"
    assert preview.hyperparameters == {
        "model_id": settings.base_model,
        "output_repo": settings.output_repo,
        "epochs": "3",
        "learning_rate": "0.0003",
        "batch_size": "8",
        "gradient_accumulation_steps": "2",
        "max_seq_length": "2048",
        "completion_only": "false",
        "use_liger_kernel": "false",
        "gradient_checkpointing": "true",
        "save_steps": "250",
        "dataloader_num_workers": "4",
        "export_gguf": "true",
        "quant": "Q8_0",
        "seed": "7",
        "output_revision": "runs/job-gguf",
    }
    assert any(
        "gguf" in warning.lower() and "overhead" in warning.lower()
        for warning in preview.warnings
    )


def test_build_training_preview_warnings_for_all_rows_and_sft(tmp_path) -> None:
    aws = make_aws()
    prepared = make_prepared(tmp_path)

    all_rows_settings = make_settings(max_rows=0)
    all_rows_preview = build_training_preview(
        all_rows_settings,
        aws,
        "job-all",
        prepared,
        build_s3_locations(aws, all_rows_settings, "job-all"),
        "training-image-uri",
    )
    assert any(
        "all" in warning.lower() and "row" in warning.lower()
        for warning in all_rows_preview.warnings
    )

    sft_settings = make_settings(
        backend=TrainingBackend.SFT_TRAINER,
        max_rows=0,
        max_seq_length=3000,
    )
    sft_preview = build_training_preview(
        sft_settings,
        aws,
        "job-sft",
        prepared,
        build_s3_locations(aws, sft_settings, "job-sft"),
        None,
    )
    assert sft_preview.environment == {}
    assert sft_preview.hyperparameters == {}
    assert sft_preview.sequence_length == "4K"
    assert sft_preview.training_image is None
    assert sft_preview.source_files == ()
    assert sft_preview.to_dict()["sequence_length"] == "4K"
    assert sft_preview.to_dict()["environment"] == {}
    assert sft_preview.to_dict()["hyperparameters"] == {}
    assert any(
        "sft-trainer" in warning.lower()
        and "gguf" in warning.lower()
        and "hugging face" in warning.lower()
        for warning in sft_preview.warnings
    )
    assert any(
        "all" in warning.lower() and "row" in warning.lower()
        for warning in sft_preview.warnings
    )
    assert len(sft_preview.warnings) == 3
    assert sft_preview.spot is False
    assert sft_preview.compute_mode == "serverless"
    assert sft_preview.training_type == "lora"
    assert sft_preview.accept_eula is False


def test_build_training_plan_model_trainer_sets_remote_source(monkeypatch, tmp_path) -> None:
    settings = make_settings()
    aws = make_aws()
    prepared = make_prepared(tmp_path)
    prepared_calls: list[tuple[TrainingSettings, Path]] = []
    job_calls: list[TrainingBackend] = []
    image_calls: list[tuple[str, str]] = []

    def fake_prepare(active_settings: TrainingSettings, work_dir: Path) -> PreparedDataset:
        prepared_calls.append((active_settings, work_dir))
        return prepared

    def fake_job_name(backend: TrainingBackend, **kwargs) -> str:
        job_calls.append(backend)
        return "guardian-job-fixed"

    def fake_image(region: str, instance_type: str) -> str:
        image_calls.append((region, instance_type))
        return "training-image-uri"

    monkeypatch.setattr(plan_module, "prepare_training_dataset", fake_prepare)
    monkeypatch.setattr(plan_module, "make_job_name", fake_job_name)
    monkeypatch.setattr(plan_module, "resolve_training_image", fake_image)

    plan = build_training_plan(settings, aws, tmp_path)

    assert prepared_calls == [(settings, tmp_path)]
    assert job_calls == [TrainingBackend.MODEL_TRAINER]
    assert image_calls == [("us-east-1", "ml.g5.xlarge")]
    assert plan.settings is settings
    assert plan.aws == aws
    assert plan.job_name == "guardian-job-fixed"
    assert plan.dataset is prepared
    assert plan.locations == build_s3_locations(aws, settings, "guardian-job-fixed")
    assert plan.training_image == "training-image-uri"
    assert plan.source_dir == Path(plan_module.__file__).parent / "remote"
    assert isinstance(plan.preview, TrainingPreview)
    assert plan.preview.job_name == "guardian-job-fixed"
    assert plan.preview.dataset_sha256 == prepared.sha256
    assert plan.preview.spot is True
    assert plan.preview.training_image == "training-image-uri"


def test_build_training_plan_sft_skips_image_and_source(monkeypatch, tmp_path) -> None:
    settings = make_settings(backend=TrainingBackend.SFT_TRAINER)
    aws = make_aws()
    prepared = make_prepared(tmp_path)
    job_calls: list[TrainingBackend] = []

    monkeypatch.setattr(
        plan_module, "prepare_training_dataset", lambda active, work_dir: prepared
    )

    def fake_job_name(backend: TrainingBackend, **kwargs) -> str:
        job_calls.append(backend)
        return "guardian-sft-job"

    def forbidden_image(region: str, instance_type: str):
        raise AssertionError("resolve_training_image must not be called for sft-trainer")

    monkeypatch.setattr(plan_module, "make_job_name", fake_job_name)
    monkeypatch.setattr(plan_module, "resolve_training_image", forbidden_image)

    plan = build_training_plan(settings, aws, tmp_path)

    assert job_calls == [TrainingBackend.SFT_TRAINER]
    assert plan.training_image is None
    assert plan.source_dir is None
    assert plan.preview.training_image is None
    assert plan.preview.source_files == ()
    assert plan.preview.sequence_length == "2K"
    assert plan.preview.environment == {}
    assert plan.preview.hyperparameters == {}
    assert any("sft-trainer" in warning.lower() for warning in plan.preview.warnings)


def test_build_training_plan_reuses_dataset_s3_uri_without_export(monkeypatch, tmp_path) -> None:
    reused_uri = "s3://my-bucket/shared/custom_250k.jsonl"
    settings = make_settings(dataset_s3_uri=reused_uri, max_rows=0)
    aws = make_aws()

    def forbidden_prepare(*args, **kwargs):
        raise AssertionError("prepare_training_dataset must not run for dataset_s3_uri")

    monkeypatch.setattr(plan_module, "prepare_training_dataset", forbidden_prepare)
    monkeypatch.setattr(plan_module, "make_job_name", lambda backend: "guardian-reused-job")
    monkeypatch.setattr(
        plan_module,
        "resolve_training_image",
        lambda region, instance_type: "training-image-uri",
    )

    plan = build_training_plan(settings, aws, tmp_path, s3_dataset_bytes=1_000_000_000)

    assert plan.dataset is None
    assert plan.locations.training_data_uri == reused_uri
    assert plan.preview.dataset_rows is None
    assert plan.preview.dataset_sha256 is None
    assert plan.preview.dataset_bytes == 1_000_000_000
    assert plan.preview.estimated_runtime is not None
    assert plan.preview.hyperparameters["dataset_path"] == "/opt/ml/input/data/train/custom_250k.jsonl"
    assert not any("all rows" in warning.lower() for warning in plan.preview.warnings)
