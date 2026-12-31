"""Opt-in live AWS dry-run smoke tests.

These are skipped unless ``GUARDIAN_LIVE_AWS_TESTS=1``. They use real AWS
credentials/config and real SageMaker SDK dry-run validation, but never submit
a training job. They write a tiny fixture dataset to S3 under the configured
prefix so the SDK can validate the real data path, and delete it afterward.
"""

from __future__ import annotations

from boto3.session import Session
import json
import os
import uuid
from pathlib import Path

import boto3
import pytest

from cerberus_training.export import ExportFormat, ExportStats
from cerberus_training.training.config import (
    TrainingBackend,
    TrainingSettings,
    make_job_name,
)
from cerberus_training.training.dataset import PreparedDataset
from cerberus_training.training.model_trainer import submit_model_trainer
from cerberus_training.training.plan import (
    TrainingPlan,
    build_s3_locations,
    build_training_preview,
    resolve_training_image,
)
from cerberus_training.training.preflight import (
    resolve_aws_identity,
    validate_sagemaker_role,
)
from cerberus_training.training.sft_trainer import submit_sft_trainer

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(
        os.environ.get("GUARDIAN_LIVE_AWS_TESTS") != "1",
        reason="set GUARDIAN_LIVE_AWS_TESTS=1 to run opt-in AWS dry-run smoke tests",
    ),
]

ROLE_ENV = "GUARDIAN_SAGEMAKER_ROLE_ARN"
REGION_ENV = "GUARDIAN_REGION"
TOKEN_PLACEHOLDER = "hf_live_smoke_placeholder"


def _require_env(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        pytest.skip(f"set {name} to run live AWS dry-run smoke tests")
    return value


def _write_prepared(tmp_path: Path) -> PreparedDataset:
    path = tmp_path / "train.jsonl"
    row = {
        "messages": [
            {"role": "user", "content": "Approve or deny this request."},
            {"role": "assistant", "content": '{"decision":"approve","reason":"smoke"}'},
        ]
    }
    path.write_text(json.dumps(row) + "\n", encoding="utf-8", newline="\n")
    return PreparedDataset(
        path=path,
        stats=ExportStats(
            rows_written=1,
            skipped_invalid=0,
            total_rows=1,
            output=path,
            format=ExportFormat.MESSAGES,
            split="train",
            approve_count=1,
            deny_count=0,
        ),
        sha256="0" * 64,
    )


def _live_session() -> Session:
    region = os.environ.get(REGION_ENV, "").strip() or "us-east-1"
    return boto3.Session(region_name=region)


def test_live_sft_dry_run_validates_without_submitting(tmp_path) -> None:
    role_arn = _require_env(ROLE_ENV)
    region = _require_env(REGION_ENV)
    dataset_id = os.environ.get("GUARDIAN_LIVE_DATASET", "Janat96/guardian-dataset-english")
    base_model = os.environ.get("GUARDIAN_LIVE_BASE_MODEL", "huggingface-llm-qwen2-5-7b-instruct")
    group = os.environ.get("GUARDIAN_LIVE_MODEL_PACKAGE_GROUP", "guardian-sft-models")
    bucket = os.environ.get("GUARDIAN_LIVE_BUCKET")
    settings = TrainingSettings(
        _env_file=None,
        backend=TrainingBackend.SFT_TRAINER,
        base_model=base_model,
        model_package_group=group,
        dataset=dataset_id,
        sagemaker_role_arn=role_arn,
        region=region,
        s3_bucket=bucket,
        s3_prefix=os.environ.get("GUARDIAN_LIVE_S3_PREFIX", "guardian/live-smoke"),
        max_run=600,
        max_wait=1200,
        hf_token=TOKEN_PLACEHOLDER,
    )
    session = _live_session()
    aws = resolve_aws_identity(settings, session=session)
    validate_sagemaker_role(settings, session=session)
    prepared = _write_prepared(tmp_path)
    job_name = f"{make_job_name(TrainingBackend.SFT_TRAINER)}-{uuid.uuid4().hex[:6]}"
    job_name = job_name[:63]
    locations = build_s3_locations(aws, settings, job_name)
    preview = build_training_preview(
        settings, aws, job_name, prepared, locations, None
    )
    plan = TrainingPlan(
        settings=settings,
        aws=aws,
        job_name=job_name,
        dataset=prepared,
        locations=locations,
        training_image=None,
        source_dir=None,
        preview=preview,
    )
    s3 = session.client("s3")
    bucket_name, key = locations.training_data_uri[5:].split("/", 1)
    s3.upload_file(str(prepared.path), bucket_name, key)
    try:
        result = submit_sft_trainer(plan, dry_run=True)
        assert result.dry_run is True
        assert result.training_job is None
    finally:
        s3.delete_object(Bucket=bucket_name, Key=key)


def test_live_custom_model_trainer_dry_run_validates_without_submitting(tmp_path) -> None:
    role_arn = _require_env(ROLE_ENV)
    region = _require_env(REGION_ENV)
    dataset_id = os.environ.get("GUARDIAN_LIVE_DATASET", "Janat96/guardian-dataset-english")
    base_model = os.environ.get("GUARDIAN_LIVE_HF_BASE_MODEL", "Janat96/guardian-qwen-latin")
    instance_type = os.environ.get("GUARDIAN_LIVE_INSTANCE_TYPE", "ml.g5.xlarge")
    settings = TrainingSettings(
        _env_file=None,
        backend=TrainingBackend.MODEL_TRAINER,
        base_model=base_model,
        dataset=dataset_id,
        instance_type=instance_type,
        sagemaker_role_arn=role_arn,
        region=region,
        s3_bucket=os.environ.get("GUARDIAN_LIVE_BUCKET"),
        max_run=600,
        max_wait=1200,
        hf_token=TOKEN_PLACEHOLDER,
    )
    session = _live_session()
    aws = resolve_aws_identity(settings, session=session)
    validate_sagemaker_role(settings, session=session)
    prepared = _write_prepared(tmp_path)
    job_name = make_job_name(TrainingBackend.MODEL_TRAINER)
    locations = build_s3_locations(aws, settings, job_name)
    image = resolve_training_image(region, instance_type)
    preview = build_training_preview(
        settings, aws, job_name, prepared, locations, image
    )
    plan = TrainingPlan(
        settings=settings,
        aws=aws,
        job_name=job_name,
        dataset=prepared,
        locations=locations,
        training_image=image,
        source_dir=None,
        preview=preview,
    )
    result = submit_model_trainer(
        plan, TOKEN_PLACEHOLDER, dry_run=True
    )
    assert result.dry_run is True
    assert result.training_job is None
