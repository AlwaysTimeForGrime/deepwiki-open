"""Contract tests for the documented managed SageMaker SFTTrainer backend.

Real boto3 clients, botocore serializers, and real SageMaker SDK objects are
used; only the botocore HTTP/service boundary is simulated.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from botocore.exceptions import ClientError
from sagemaker.core.helper.session_helper import Session
from sagemaker.core.resources import TrainingJob
from sagemaker.core.training.configs import TrainingJobCompute
from sagemaker.train import ModelTrainer, SFTTrainer  # pylint: disable=no-name-in-module
from sagemaker.train.common import TrainingType

from boundary import BoundaryBotoSession, hub_model_response
from cerberus_training.export import ExportFormat, ExportStats
from cerberus_training.training.config import TrainingBackend, TrainingSettings
from cerberus_training.training.dataset import PreparedDataset
from cerberus_training.training.diagnostics import DiagnosticError
from cerberus_training.training.plan import (
    TrainingPlan,
    build_s3_locations,
    build_training_preview,
)
from cerberus_training.training.preflight import AwsIdentity
from cerberus_training.training.sft_trainer import (
    _wrap_sdk_error,
    build_sft_trainer,
    submit_sft_trainer,
)

PAYLOAD = '{"messages": [{"role": "user", "content": "hi"}]}\n'
HUB_MODEL = "huggingface-llm-qwen2-5-7b-instruct"
ROLE_ARN = "arn:aws:iam::123456789012:role/SageMakerRole"


def client_error(code: str, message: str = "error") -> ClientError:
    return ClientError(
        {"Error": {"Code": code, "Message": message}},
        "TestOperation",
    )


def make_settings(**overrides: object) -> TrainingSettings:
    values: dict[str, object] = {
        "_env_file": None,
        "backend": TrainingBackend.SFT_TRAINER,
        "base_model": HUB_MODEL,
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
    path.parent.mkdir(parents=True, exist_ok=True)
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


def make_plan(tmp_path: Path, **settings_overrides: object) -> TrainingPlan:
    settings = make_settings(**settings_overrides)
    aws = make_aws()
    prepared = make_prepared(tmp_path)
    job_name = "guardian-sft-trainer-20261218-010203-abc123"
    locations = build_s3_locations(aws, settings, job_name)
    preview = build_training_preview(
        settings, aws, job_name, prepared, locations, None
    )
    return TrainingPlan(
        settings=settings,
        aws=aws,
        job_name=job_name,
        dataset=prepared,
        locations=locations,
        training_image=None,
        source_dir=None,
        preview=preview,
    )


def make_session(**kwargs: object) -> tuple[BoundaryBotoSession, Session]:
    boundary = BoundaryBotoSession(**kwargs)
    return boundary, Session(boto_session=boundary)


def test_build_sft_trainer_constructs_real_sdk_trainer_serverless(tmp_path) -> None:
    plan = make_plan(tmp_path)
    boundary, session = make_session()

    trainer = build_sft_trainer(plan, sagemaker_session=session)

    assert isinstance(trainer, SFTTrainer)
    assert trainer.training_type is TrainingType.LORA
    assert trainer.compute is None
    assert trainer.sequence_length == "2K"
    assert trainer.accept_eula is False
    assert trainer.role == ROLE_ARN
    assert trainer.base_job_name == plan.job_name
    assert trainer.model_package_group == "guardian-sft-models"
    assert trainer.training_dataset == plan.locations.training_data_uri
    assert trainer.s3_output_path == plan.locations.output_s3_uri
    stopping = trainer.stopping_condition
    assert stopping.max_runtime_in_seconds == 1800
    assert stopping.max_wait_time_in_seconds == 3600
    # Real SDK resolution against SageMaker Hub ran through the boundary stub.
    hub_calls = boundary.calls_to("sagemaker", "DescribeHubContent")
    assert hub_calls
    assert all(call["HubContentName"] == HUB_MODEL for call in hub_calls)
    assert all(
        call["HubContentType"] == "Model" for call in hub_calls
    )


def test_build_sft_trainer_full_and_accept_eula(tmp_path) -> None:
    plan = make_plan(tmp_path, sft_training_type="full", accept_eula=True)
    _, session = make_session()
    trainer = build_sft_trainer(plan, sagemaker_session=session)
    assert trainer.training_type is TrainingType.FULL
    assert trainer.accept_eula is True


def test_build_sft_trainer_serverful_uses_plain_TrainingJobCompute(tmp_path) -> None:
    plan = make_plan(tmp_path, sft_compute="serverful")
    _, session = make_session()
    trainer = build_sft_trainer(plan, sagemaker_session=session)
    assert isinstance(trainer, SFTTrainer)
    assert isinstance(trainer.compute, TrainingJobCompute)
    assert trainer.compute.instance_type == "ml.g5.xlarge"
    assert trainer.compute.instance_count == 1
    assert getattr(trainer.compute, "enable_managed_spot_training", None) is not True
    assert trainer.model_package_group is None


def test_submit_sft_trainer_dry_run_uses_real_sdk_without_submitting(tmp_path) -> None:
    plan = make_plan(tmp_path)
    boundary, session = make_session()

    result = submit_sft_trainer(plan, dry_run=True, sagemaker_session=session)

    assert result.dry_run is True
    assert result.job_name == plan.job_name
    assert result.training_job is None
    assert isinstance(result.trainer, SFTTrainer)
    assert ("sagemaker", "CreateTrainingJob") not in boundary.operations()
    assert ("sagemaker", "DescribeHubContent") in boundary.operations()


def test_submit_sft_trainer_submits_documented_serverless_request(tmp_path) -> None:
    plan = make_plan(tmp_path, max_run=600)
    boundary, session = make_session()

    result = submit_sft_trainer(plan, dry_run=False, sagemaker_session=session)

    assert isinstance(result.training_job, TrainingJob)
    assert result.job_name == result.training_job.training_job_name
    create_calls = boundary.calls_to("sagemaker", "CreateTrainingJob")
    assert len(create_calls) == 1
    serialized = boundary.requests_to("sagemaker", "CreateTrainingJob")[0]
    body = json.loads(serialized["body"].decode("utf-8"))
    assert body["RoleArn"] == ROLE_ARN
    assert body["ServerlessJobConfig"]["BaseModelArn"].endswith(
        f"/Model/{HUB_MODEL}/1.0.0"
    )
    assert body["ServerlessJobConfig"]["JobType"] == "FineTuning"
    assert body["ServerlessJobConfig"]["CustomizationTechnique"] == "SFT"
    assert body["ServerlessJobConfig"]["Peft"] == "LORA"
    assert body["ServerlessJobConfig"]["SequenceLength"] == "2K"
    assert (
        body["ModelPackageConfig"]["ModelPackageGroupArn"]
        == "arn:aws:sagemaker:us-east-1:123456789012:model-package-group/guardian-sft-models"
    )
    assert body["InputDataConfig"][0]["ChannelName"] == "train"
    assert (
        body["InputDataConfig"][0]["DataSource"]["S3DataSource"]["S3Uri"]
        == plan.locations.training_data_uri
    )
    assert body["OutputDataConfig"]["S3OutputPath"] == plan.locations.output_s3_uri
    assert body["StoppingCondition"]["MaxRuntimeInSeconds"] == 600
    assert body["StoppingCondition"]["MaxWaitTimeInSeconds"] == 2400
    assert "EnableManagedSpotTraining" not in body
    assert "ResourceConfig" not in body
    assert "algorithm_specification" not in body


def test_submit_sft_trainer_trains_in_dry_run_then_submit_sequence(tmp_path) -> None:
    plan = make_plan(tmp_path)
    boundary, session = make_session()

    submit_sft_trainer(plan, dry_run=False, sagemaker_session=session)

    # Dry-run validation happens before real submission after staging.
    operations = boundary.operations()
    create_index = operations.index(("sagemaker", "CreateTrainingJob"))
    assert operations[:create_index].count(("s3", "ListObjectsV2")) >= 2


def test_submit_sft_trainer_creates_missing_package_group_via_sdk(tmp_path) -> None:
    plan = make_plan(tmp_path)
    boundary, session = make_session()
    state = {"created": False}
    group_arn = (
        "arn:aws:sagemaker:us-east-1:123456789012:"
        "model-package-group/guardian-sft-models"
    )

    def describe(params: dict[str, object]) -> dict[str, object]:
        if not state["created"]:
            raise client_error("ResourceNotFound")
        name = str(params["ModelPackageGroupName"])
        return {
            "ModelPackageGroupName": name,
            "ModelPackageGroupArn": group_arn,
            "ModelPackageGroupStatus": "Completed",
            "CreationTime": "2026-01-01T00:00:00Z",
            "CreatedBy": {"UserProfileName": "tester"},
        }

    def create(params: dict[str, object]) -> dict[str, object]:
        del params
        state["created"] = True
        return {"ModelPackageGroupArn": group_arn}

    boundary.add_response(
        "sagemaker", "DescribeModelPackageGroup", describe
    )
    boundary.add_response("sagemaker", "CreateModelPackageGroup", create)

    submit_sft_trainer(plan, dry_run=False, sagemaker_session=session)

    creates = boundary.calls_to("sagemaker", "CreateModelPackageGroup")
    assert len(creates) == 1
    assert creates[0]["ModelPackageGroupName"] == "guardian-sft-models"
    body = json.loads(
        boundary.requests_to("sagemaker", "CreateTrainingJob")[0]["body"]
    )
    assert (
        body["ModelPackageConfig"]["ModelPackageGroupArn"] == group_arn
    )


def test_submit_sft_trainer_dry_run_does_not_create_missing_group(tmp_path) -> None:
    plan = make_plan(tmp_path)
    boundary, session = make_session()
    boundary.add_response(
        "sagemaker",
        "DescribeModelPackageGroup",
        lambda _params: (_ for _ in ()).throw(client_error("ResourceNotFound")),
    )

    with pytest.raises(DiagnosticError) as excinfo:
        submit_sft_trainer(plan, dry_run=True, sagemaker_session=session)

    assert boundary.calls_to("sagemaker", "CreateModelPackageGroup") == []
    assert "model" in str(excinfo.value).lower() or "group" in str(excinfo.value).lower()


def test_submit_sft_trainer_gated_model_eula_diagnostic(tmp_path) -> None:
    plan = make_plan(tmp_path)
    boundary, session = make_session()
    boundary.add_response(
        "sagemaker",
        "DescribeHubContent",
        lambda params: hub_model_response(name=params["HubContentName"], gated=True),
    )

    with pytest.raises(DiagnosticError) as excinfo:
        submit_sft_trainer(plan, dry_run=True, sagemaker_session=session)

    diagnostic = excinfo.value.diagnostic
    assert diagnostic.field == "accept_eula"
    assert any("--accept-eula" in hint for hint in diagnostic.hints)


def test_submit_sft_trainer_unknown_hub_model_diagnostic(tmp_path) -> None:
    plan = make_plan(tmp_path, base_model="not-a-real-hub-model")
    boundary, session = make_session()
    boundary.add_response(
        "sagemaker",
        "DescribeHubContent",
        lambda _params: (_ for _ in ()).throw(
            client_error("ResourceNotFound", "model not found")
        ),
    )

    with pytest.raises(DiagnosticError) as excinfo:
        submit_sft_trainer(plan, dry_run=True, sagemaker_session=session)

    diagnostic = excinfo.value.diagnostic
    assert diagnostic.field in {"base_model", None}
    assert "not-a-real-hub-model" in str(diagnostic.reason or str(diagnostic))
    assert any("list_supported_models" in hint for hint in diagnostic.hints)


def test_submit_sft_trainer_does_not_patch_model_trainer_from_recipe(tmp_path) -> None:
    plan = make_plan(tmp_path)
    boundary, session = make_session()
    descriptor = ModelTrainer.__dict__["from_recipe"]

    submit_sft_trainer(plan, dry_run=True, sagemaker_session=session)

    assert ModelTrainer.__dict__["from_recipe"] is descriptor
    assert not hasattr(ModelTrainer, "_guardian_original_from_recipe")


def test_serverful_sdk_windows_tempfile_error_has_actionable_diagnostic(tmp_path) -> None:
    plan = make_plan(tmp_path, sft_compute="serverful")
    wrapped = _wrap_sdk_error(
        PermissionError(32, "The process cannot access the file because it is being used"),
        plan,
    )
    assert wrapped.diagnostic.field == "sft_compute"
    assert wrapped.diagnostic.value == "serverful"
    assert any("serverless" in hint for hint in wrapped.diagnostic.hints)
    assert any("Windows" in hint for hint in wrapped.diagnostic.hints)
