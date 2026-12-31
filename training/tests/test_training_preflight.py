"""Boundary tests for AWS/Hugging Face preflight helpers.

AWS tests use real boto3 clients with botocore event-boundary responses; Hugging
Face tests use real HfApi calls over httpx2.MockTransport.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from botocore.exceptions import ClientError

from boundary import BoundaryBotoSession, HfHttpBoundary
from cerberus_training.training.config import TrainingBackend, TrainingSettings
from cerberus_training.training.diagnostics import DiagnosticError
from cerberus_training.training.preflight import (
    AwsIdentity,
    ensure_output_repo,
    resolve_aws_identity,
    upload_dataset,
    validate_hf_access,
    validate_sagemaker_role,
    verify_dataset_s3_uri,
)

ROLE_ARN = "arn:aws:iam::123456789012:role/SageMakerRole"


def make_settings(
    backend: TrainingBackend = TrainingBackend.MODEL_TRAINER,
    **overrides: object,
) -> TrainingSettings:
    values: dict[str, object] = {
        "_env_file": None,
        "backend": backend,
        "sagemaker_role_arn": ROLE_ARN,
        "region": "us-east-1",
        "hf_token": "hf_raw_secret_token",
    }
    values.update(overrides)
    return TrainingSettings(**values)


def aws_identity() -> AwsIdentity:
    return AwsIdentity(
        account_id="123456789012",
        region="us-east-1",
        caller_arn="arn:aws:iam::123456789012:user/tester",
        bucket="my-bucket",
    )


def test_resolve_aws_identity_derives_default_bucket_with_real_clients() -> None:
    boundary = BoundaryBotoSession()
    identity = resolve_aws_identity(make_settings(), session=boundary)
    assert identity == AwsIdentity(
        account_id="123456789012",
        region="us-east-1",
        caller_arn="arn:aws:iam::123456789012:user/tester",
        bucket="sagemaker-us-east-1-123456789012",
    )
    assert boundary.operations() == [
        ("sts", "GetCallerIdentity"),
        ("s3", "HeadBucket"),
    ]
    assert boundary.calls_to("s3", "HeadBucket") == [
        {"Bucket": "sagemaker-us-east-1-123456789012"}
    ]


def test_resolve_aws_identity_uses_explicit_bucket_and_region() -> None:
    boundary = BoundaryBotoSession(region_name="eu-west-1")
    settings = make_settings(region="eu-west-1", s3_bucket="my-custom-bucket")
    identity = resolve_aws_identity(settings, session=boundary)
    assert identity.region == "eu-west-1"
    assert identity.bucket == "my-custom-bucket"
    assert boundary.calls_to("s3", "HeadBucket") == [{"Bucket": "my-custom-bucket"}]


def test_resolve_aws_identity_missing_region_diagnostic() -> None:
    boundary = BoundaryBotoSession(region_name=None)
    with pytest.raises(DiagnosticError) as excinfo:
        resolve_aws_identity(make_settings(region=None), session=boundary)
    diagnostic = excinfo.value.diagnostic
    assert diagnostic.field == "region"
    assert any("--region" in hint for hint in diagnostic.hints)


def test_resolve_aws_identity_missing_bucket_diagnostic() -> None:
    boundary = BoundaryBotoSession()

    def fail(_params):
        raise ClientError(
            {
                "Error": {"Code": "NoSuchBucket", "Message": "missing"},
                "ResponseMetadata": {
                    "RequestId": "req-bucket",
                    "HTTPStatusCode": 404,
                },
            },
            "HeadBucket",
        )

    boundary.add_response("s3", "HeadBucket", fail)
    with pytest.raises(DiagnosticError) as excinfo:
        resolve_aws_identity(make_settings(), session=boundary)
    diagnostic = excinfo.value.diagnostic
    assert diagnostic.field == "s3_bucket"
    assert diagnostic.context["error_code"] == "NoSuchBucket"
    assert diagnostic.context["request_id"] == "req-bucket"
    assert any("aws s3 mb s3://sagemaker-us-east-1-123456789012" in hint for hint in diagnostic.hints)


def test_resolve_aws_identity_wraps_sts_failure_diagnostic() -> None:
    boundary = BoundaryBotoSession()

    def fail(_params):
        raise ClientError(
            {
                "Error": {"Code": "ExpiredToken", "Message": "token expired"},
                "ResponseMetadata": {
                    "RequestId": "req-sts",
                    "HTTPStatusCode": 400,
                },
            },
            "GetCallerIdentity",
        )

    boundary.add_response("sts", "GetCallerIdentity", fail)
    with pytest.raises(DiagnosticError) as excinfo:
        resolve_aws_identity(make_settings(), session=boundary)
    diagnostic = excinfo.value.diagnostic
    assert diagnostic.context["error_code"] == "ExpiredToken"
    assert diagnostic.context["request_id"] == "req-sts"
    assert any("aws login" in hint for hint in diagnostic.hints)


def test_resolve_aws_identity_requires_role_arn() -> None:
    with pytest.raises(DiagnosticError) as excinfo:
        resolve_aws_identity(make_settings(sagemaker_role_arn="bad"), session=BoundaryBotoSession())
    assert excinfo.value.diagnostic.field == "sagemaker_role_arn"
    assert any("--role-arn" in hint for hint in excinfo.value.diagnostic.hints)


def test_validate_sagemaker_role_uses_real_sdk_iam_calls() -> None:
    boundary = BoundaryBotoSession()
    resolved = validate_sagemaker_role(make_settings(), session=boundary)
    assert resolved == ROLE_ARN
    operations = boundary.operations()
    assert ("iam", "SimulatePrincipalPolicy") in operations
    assert ("iam", "GetRole") in operations


def test_validate_sagemaker_role_denied_permissions_raise_diagnostic() -> None:
    boundary = BoundaryBotoSession()

    def denied(params):
        actions = params.get("ActionNames") or []
        if not actions:
            # SimulatePrincipalPolicy request params can include body payload in
            # paginator calls; use a broadly denied response that SDK consumes.
            actions = ["ecr:GetAuthorizationToken"]
        return {
            "EvaluationResults": [
                {
                    "EvalActionName": action,
                    "EvalDecision": "explicitDeny",
                }
                for action in actions[:1]
            ],
            "IsTruncated": False,
        }

    boundary.add_response("iam", "SimulatePrincipalPolicy", denied)
    with pytest.raises(DiagnosticError) as excinfo:
        validate_sagemaker_role(make_settings(), session=boundary)
    diagnostic = excinfo.value.diagnostic
    assert diagnostic.field == "sagemaker_role_arn"
    assert diagnostic.value == ROLE_ARN
    assert any("trust" in hint.lower() or "permission" in hint.lower() for hint in diagnostic.hints)


def test_hf_access_model_trainer_requires_write_and_checks_model_and_dataset() -> None:
    with HfHttpBoundary(role="write") as hf:
        validate_hf_access(make_settings(), "hf_raw_secret_token")
    paths = [path for _, path in hf.calls]
    assert "/api/whoami-v2" in paths
    assert "/api/models/Janat96/guardian-qwen-latin" in paths
    assert "/api/datasets/Janat96/guardian-dataset-english" in paths


def test_hf_access_sft_allows_read_only_and_skips_hf_model_info() -> None:
    with HfHttpBoundary(role="read") as hf:
        validate_hf_access(
            make_settings(backend=TrainingBackend.SFT_TRAINER),
            "hf_read_token",
        )
    paths = [path for _, path in hf.calls]
    assert "/api/whoami-v2" in paths
    assert "/api/datasets/Janat96/guardian-dataset-english" in paths
    assert not any(path.startswith("/api/models/") for path in paths)


def test_hf_access_model_trainer_rejects_read_only_token_with_diagnostic() -> None:
    with HfHttpBoundary(role="read"):
        with pytest.raises(DiagnosticError) as excinfo:
            validate_hf_access(make_settings(), "hf_read_token")
    diagnostic = excinfo.value.diagnostic
    assert diagnostic.field == "hf_token"
    assert diagnostic.value == "<redacted>"
    assert any("sft-trainer" in hint for hint in diagnostic.hints)
    assert "hf_read_token" not in str(diagnostic)


def test_hf_access_invalid_token_reports_redacted_diagnostic() -> None:
    with HfHttpBoundary(role="unauthorized"):
        with pytest.raises(DiagnosticError) as excinfo:
            validate_hf_access(make_settings(), "hf_secret_bad_token")
    diagnostic = excinfo.value.diagnostic
    assert diagnostic.field == "hf_token"
    assert diagnostic.value == "<redacted>"
    assert "hf_secret_bad_token" not in str(diagnostic)


def test_hf_access_missing_model_and_dataset_errors_include_identifiers() -> None:
    settings = make_settings(base_model="org/missing-model", dataset="org/missing-dataset")
    with HfHttpBoundary(role="write") as hf:
        hf.fail["/api/models/"] = (404, "Repository not found")
        hf.fail["/api/datasets/"] = (404, "Dataset not found")
        with pytest.raises(DiagnosticError) as excinfo:
            validate_hf_access(settings, "hf_token")
        assert excinfo.value.diagnostic.field == "base_model"
        assert excinfo.value.diagnostic.value == "org/missing-model"
        with pytest.raises(DiagnosticError) as excinfo2:
            # Bypass model check by making model succeed for dataset test.
            hf.fail.pop("/api/models/", None)
            validate_hf_access(settings, "hf_token")
        assert excinfo2.value.diagnostic.field == "dataset"
        assert excinfo2.value.diagnostic.value == "org/missing-dataset"


def test_ensure_output_repo_uses_real_hf_http_boundary() -> None:
    with HfHttpBoundary(role="write") as hf:
        ensure_output_repo(make_settings(), "hf_write_token")
    assert any(method == "POST" and path == "/api/repos/create" for method, path in hf.calls)


def test_ensure_output_repo_maps_errors_with_repo_name() -> None:
    with HfHttpBoundary(role="write") as hf:
        hf.fail["/api/models/Janat96/guardian-qwen-latin-sft"] = (404, "not found")
        hf.fail["/api/repos/create"] = (403, "Forbidden")
        with pytest.raises(DiagnosticError) as excinfo:
            ensure_output_repo(make_settings(), "hf_write_token")
    assert excinfo.value.diagnostic.field == "output_repo"
    assert excinfo.value.diagnostic.value == "Janat96/guardian-qwen-latin-sft"


def test_upload_dataset_uploads_with_real_boto3_client(tmp_path) -> None:
    local = tmp_path / "train.jsonl"
    local.write_text('{"messages": []}\n', encoding="utf-8")
    boundary = BoundaryBotoSession()
    aws = aws_identity()
    upload_dataset(
        aws,
        "s3://my-bucket/guardian/training/job/datasets/train.jsonl",
        local,
        session=boundary,
    )
    put_calls = boundary.calls_to("s3", "PutObject")
    assert put_calls
    assert put_calls[0]["Bucket"] == "my-bucket"
    assert put_calls[0]["Key"] == "guardian/training/job/datasets/train.jsonl"


def test_upload_dataset_rejects_bad_uri(tmp_path) -> None:
    with pytest.raises(ValueError):
        upload_dataset(aws_identity(), "not-s3", tmp_path / "x", session=BoundaryBotoSession())
    with pytest.raises(ValueError):
        upload_dataset(aws_identity(), "s3://bucket-only", tmp_path / "x", session=BoundaryBotoSession())


def test_verify_dataset_s3_uri_and_skip_hf_dataset_check() -> None:
    boundary = BoundaryBotoSession()
    boundary.add_response("s3", "HeadObject", {"ContentLength": 1_000_000})
    settings = make_settings(
        dataset_s3_uri="s3://my-bucket/cache/train.jsonl",
        dataset="org/private-or-missing-dataset",
    )
    aws = aws_identity()
    assert verify_dataset_s3_uri(settings, aws, session=boundary) == 1_000_000
    head_calls = boundary.calls_to("s3", "HeadObject")
    assert head_calls == [{"Bucket": "my-bucket", "Key": "cache/train.jsonl"}]

    with HfHttpBoundary(role="write") as hf:
        hf.fail["/api/datasets/"] = (404, "not found")
        validate_hf_access(settings, "hf_token")
    assert not any(path.startswith("/api/datasets/") for _, path in hf.calls)

    boundary_empty = BoundaryBotoSession()
    boundary_empty.add_response("s3", "HeadObject", {"ContentLength": 0})
    with pytest.raises(DiagnosticError) as excinfo:
        verify_dataset_s3_uri(settings, aws, session=boundary_empty)
    assert excinfo.value.diagnostic.field == "dataset_s3_uri"

    boundary_missing = BoundaryBotoSession()

    def missing_obj(_params):
        raise ClientError(
            {"Error": {"Code": "NoSuchKey", "Message": "missing"}},
            "HeadObject",
        )

    boundary_missing.add_response("s3", "HeadObject", missing_obj)
    with pytest.raises(DiagnosticError) as excinfo_missing:
        verify_dataset_s3_uri(settings, aws, session=boundary_missing)
    assert excinfo_missing.value.diagnostic.field == "dataset_s3_uri"
