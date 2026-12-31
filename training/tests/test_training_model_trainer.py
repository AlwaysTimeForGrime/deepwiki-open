"""Contract tests for the custom Spot SageMaker ModelTrainer backend.

Only the botocore HTTP boundary is simulated; real boto3 clients and real
SageMaker SDK ModelTrainer/config objects produce and validate the serialized
CreateTrainingJob request.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from botocore.exceptions import ClientError
from sagemaker.core.helper.session_helper import Session
from sagemaker.core.resources import TrainingJob
from sagemaker.train import ModelTrainer  # pylint: disable=no-name-in-module

from boundary import BoundaryBotoSession
from cerberus_training.export import ExportFormat, ExportStats
from cerberus_training.training.config import TrainingBackend, TrainingSettings
from cerberus_training.training.dataset import PreparedDataset
from cerberus_training.training.diagnostics import DiagnosticError
from cerberus_training.training.model_trainer import (
    build_compute,
    build_hyperparameters,
    build_model_trainer,
    build_stopping_condition,
    remote_source_dir,
    submit_model_trainer,
)
from cerberus_training.training.plan import (
    TrainingPlan,
    build_s3_locations,
    build_training_preview,
)
from cerberus_training.training.preflight import AwsIdentity

ROLE_ARN = "arn:aws:iam::123456789012:role/SageMakerRole"
IMAGE = "123456789012.dkr.ecr.us-east-1.amazonaws.com/huggingface:latest"


def make_settings(**overrides: object) -> TrainingSettings:
    values: dict[str, object] = {
        "_env_file": None,
        "backend": TrainingBackend.MODEL_TRAINER,
        "sagemaker_role_arn": ROLE_ARN,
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
    path.write_text('{"messages": []}\n', encoding="utf-8", newline="\n")
    return PreparedDataset(
        path=path,
        stats=ExportStats(
            rows_written=10,
            skipped_invalid=0,
            total_rows=10,
            output=path,
            format=ExportFormat.MESSAGES,
            split="train",
            approve_count=5,
            deny_count=5,
        ),
        sha256="b" * 64,
    )


def make_plan(tmp_path: Path, **settings_overrides: object) -> TrainingPlan:
    settings = make_settings(**settings_overrides)
    aws = make_aws()
    prepared = make_prepared(tmp_path)
    job_name = "guardian-model-trainer-20261218-010203-abc123"
    locations = build_s3_locations(aws, settings, job_name)
    preview = build_training_preview(
        settings, aws, job_name, prepared, locations, IMAGE
    )
    return TrainingPlan(
        settings=settings,
        aws=aws,
        job_name=job_name,
        dataset=prepared,
        locations=locations,
        training_image=IMAGE,
        source_dir=remote_source_dir(),
        preview=preview,
    )


def make_session() -> tuple[BoundaryBotoSession, Session]:
    boundary = BoundaryBotoSession()
    return boundary, Session(boto_session=boundary)


def test_build_model_trainer_uses_real_sdk_spot_compute_and_config(tmp_path) -> None:
    plan = make_plan(tmp_path, batch_size=8, export_gguf=True)
    _, session = make_session()

    trainer = build_model_trainer(
        plan, "hf_secret", sagemaker_session=session
    )

    assert isinstance(trainer, ModelTrainer)
    assert trainer.compute.enable_managed_spot_training is True
    assert trainer.compute.instance_type == "ml.g5.xlarge"
    assert trainer.compute.instance_count == 1
    assert trainer.compute.volume_size_in_gb == 30
    assert trainer.stopping_condition.max_runtime_in_seconds == 1800
    assert trainer.stopping_condition.max_wait_time_in_seconds == 3600
    assert trainer.role == ROLE_ARN
    assert trainer.base_job_name == plan.job_name
    assert trainer.checkpoint_config.s3_uri == plan.locations.checkpoint_s3_uri
    assert trainer.output_data_config.s3_output_path == plan.locations.output_s3_uri
    source_code = trainer.source_code
    assert Path(source_code.source_dir) == remote_source_dir()
    assert source_code.entry_script == "entrypoint.py"
    assert source_code.requirements == "requirements.txt"
    assert trainer.hyperparameters["batch_size"] == "8"
    assert trainer.hyperparameters["export_gguf"] == "true"


def test_build_compute_hyperparameters_and_stopping_condition_helpers(tmp_path) -> None:
    settings = make_settings(export_gguf=True, quant="Q5_K_M", max_run=900)
    plan = make_plan(tmp_path, export_gguf=True, quant="Q5_K_M", max_run=900)
    compute = build_compute(settings)
    assert compute.enable_managed_spot_training is True
    assert compute.instance_type == "ml.g5.xlarge"
    assert compute.instance_count == 1
    stopping = build_stopping_condition(settings)
    assert stopping.max_runtime_in_seconds == 900
    assert stopping.max_wait_time_in_seconds == 2700
    hyperparameters = build_hyperparameters(plan)
    assert hyperparameters == {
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
        "export_gguf": "true",
        "quant": "Q5_K_M",
        "seed": "2026",
        "output_revision": "runs/guardian-model-trainer-20261218-010203-abc123",
    }


def test_submit_model_trainer_real_request_contains_spot_and_hyperparameters(
    tmp_path,
) -> None:
    plan = make_plan(
        tmp_path,
        epochs=2,
        learning_rate=3e-5,
        batch_size=6,
        gradient_accumulation_steps=2,
        completion_only=False,
        output_revision="runs/explicit-branch",
        use_liger_kernel=False,
        gradient_checkpointing=True,
        save_steps=250,
        dataloader_num_workers=4,
        max_run=600,
        export_gguf=True,
        quant="Q8_0",
    )
    boundary, session = make_session()

    result = submit_model_trainer(
        plan, "hf_secret", dry_run=False, sagemaker_session=session
    )

    assert isinstance(result.training_job, TrainingJob)
    assert result.job_name == result.training_job.training_job_name
    create_requests = boundary.requests_to("sagemaker", "CreateTrainingJob")
    assert len(create_requests) == 1
    body = json.loads(create_requests[0]["body"].decode("utf-8"))
    assert body["TrainingJobName"] == result.job_name
    assert body["RoleArn"] == ROLE_ARN
    assert body["ResourceConfig"]["InstanceType"] == "ml.g5.xlarge"
    assert body["ResourceConfig"]["InstanceCount"] == 1
    assert body["EnableManagedSpotTraining"] is True
    assert body["StoppingCondition"]["MaxRuntimeInSeconds"] == 600
    assert body["StoppingCondition"]["MaxWaitTimeInSeconds"] == 2400
    assert body["OutputDataConfig"]["S3OutputPath"] == plan.locations.output_s3_uri
    assert body["CheckpointConfig"]["S3Uri"] == plan.locations.checkpoint_s3_uri
    train_channels = [
        channel
        for channel in body["InputDataConfig"]
        if channel["ChannelName"] == "train"
    ]
    assert len(train_channels) == 1
    assert (
        train_channels[0]["DataSource"]["S3DataSource"]["S3Uri"]
        == plan.locations.training_data_uri
    )
    hyperparameters = body["HyperParameters"]
    assert hyperparameters["model_id"] == "Janat96/guardian-qwen-latin"
    assert hyperparameters["output_revision"] == "runs/explicit-branch"
    assert hyperparameters["epochs"] == "2"
    assert hyperparameters["learning_rate"] == "3e-05"
    assert hyperparameters["batch_size"] == "6"
    assert hyperparameters["gradient_accumulation_steps"] == "2"
    assert hyperparameters["completion_only"] == "false"
    assert hyperparameters["use_liger_kernel"] == "false"
    assert hyperparameters["gradient_checkpointing"] == "true"
    assert hyperparameters["save_steps"] == "250"
    assert hyperparameters["dataloader_num_workers"] == "4"
    assert hyperparameters["export_gguf"] == "true"
    assert hyperparameters["quant"] == "Q8_0"
    assert body["Environment"]["HF_TOKEN"] == "hf_secret"
    assert body["Environment"]["HF_HUB_DISABLE_TELEMETRY"] == "1"
    # Real SDK staged source code to S3 via PutObject at the boundary.
    assert ("s3", "PutObject") in boundary.operations()


def test_submit_model_trainer_dry_run_does_not_create_job(tmp_path) -> None:
    plan = make_plan(tmp_path)
    boundary, session = make_session()

    result = submit_model_trainer(
        plan, "hf_secret", dry_run=True, sagemaker_session=session
    )

    assert result.dry_run is True
    assert result.job_name == plan.job_name
    assert result.training_job is None
    assert isinstance(result.trainer, ModelTrainer)
    assert ("sagemaker", "CreateTrainingJob") not in boundary.operations()


def test_submit_model_trainer_wraps_client_error_with_diagnostic_context(tmp_path) -> None:
    plan = make_plan(tmp_path)
    boundary, session = make_session()

    def fail(_params):
        raise ClientError(
            {
                "Error": {"Code": "AccessDeniedException", "Message": "denied"},
                "ResponseMetadata": {
                    "RequestId": "req-123",
                    "HTTPStatusCode": 400,
                },
            },
            "CreateTrainingJob",
        )

    boundary.add_response("sagemaker", "CreateTrainingJob", fail)

    with pytest.raises(DiagnosticError) as excinfo:
        submit_model_trainer(
            plan, "hf_secret", dry_run=False, sagemaker_session=session
        )

    diagnostic = excinfo.value.diagnostic
    assert diagnostic.context["error_code"] == "AccessDeniedException"
    assert diagnostic.context["request_id"] == "req-123"
    assert diagnostic.context["http_status"] == 400
    assert diagnostic.context["region"] == "us-east-1"
    assert any("IAM" in hint for hint in diagnostic.hints)


def test_build_model_trainer_rejects_long_hf_token_before_sdk_call(tmp_path) -> None:
    plan = make_plan(tmp_path)
    boundary, session = make_session()
    with pytest.raises(DiagnosticError) as excinfo:
        build_model_trainer(
            plan,
            "hf_" + "x" * 600,
            sagemaker_session=session,
        )
    diagnostic = excinfo.value.diagnostic
    assert diagnostic.field == "environment.HF_TOKEN"
    assert diagnostic.value == "<redacted>"
    assert "512" in str(diagnostic)
    assert boundary.calls == []


def test_build_model_trainer_rejects_managed_sft_only_options(tmp_path) -> None:
    plan = make_plan(tmp_path, sft_compute="serverful")
    _, session = make_session()
    with pytest.raises(DiagnosticError) as excinfo:
        build_model_trainer(plan, "hf_secret", sagemaker_session=session)
    assert excinfo.value.diagnostic.field == "sft_compute"


def test_submit_model_trainer_on_demand_disables_spot_and_omits_max_wait(tmp_path) -> None:
    plan = make_plan(tmp_path, spot=False, max_run=900)
    boundary, session = make_session()

    compute = build_compute(plan.settings)
    assert compute.enable_managed_spot_training is False
    stopping = build_stopping_condition(plan.settings)
    assert stopping.max_runtime_in_seconds == 900
    assert not isinstance(stopping.max_wait_time_in_seconds, int)

    result = submit_model_trainer(
        plan, "hf_secret", dry_run=False, sagemaker_session=session
    )

    assert isinstance(result.training_job, TrainingJob)
    create_requests = boundary.requests_to("sagemaker", "CreateTrainingJob")
    assert len(create_requests) == 1
    body = json.loads(create_requests[0]["body"].decode("utf-8"))
    assert body.get("EnableManagedSpotTraining") is False
    assert body["StoppingCondition"]["MaxRuntimeInSeconds"] == 900
    assert "MaxWaitTimeInSeconds" not in body["StoppingCondition"]
