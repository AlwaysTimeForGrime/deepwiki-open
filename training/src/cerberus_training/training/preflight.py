"""Read-only AWS/Hugging Face preflight checks and gated write helpers."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

import boto3
from botocore.exceptions import BotoCoreError, ClientError
from huggingface_hub import HfApi
from sagemaker.core.helper import (  # pylint: disable=no-name-in-module
    RoleValidationError,
    resolve_and_validate_role,
)

from cerberus_training.training.config import TrainingBackend, TrainingSettings
from cerberus_training.training.diagnostics import (
    Diagnostic,
    DiagnosticError,
    client_error_diagnostic,
)

_BUCKET_ERROR_CODES = {
    "403",
    "404",
    "AccessDenied",
    "Forbidden",
    "NoSuchBucket",
    "NotFound",
}
_BUCKET_ERROR_STATUS_CODES = {403, 404}
_READ_ONLY_HF_ROLES = {"read", "read-only", "readonly"}


@dataclass(frozen=True)
class AwsIdentity:
    """Resolved AWS account/region identity and the training artifact bucket."""

    account_id: str
    region: str
    caller_arn: str
    bucket: str


def _mapping_or_attr(value: object, key: str) -> object | None:
    if isinstance(value, Mapping):
        # pyrefly: ignore[partially-unknown-type]
        return value.get(key)
    return getattr(value, key, None)


def _hf_token_role(whoami_info: object) -> str | None:
    auth = _mapping_or_attr(whoami_info, "auth")
    access_token = _mapping_or_attr(auth, "accessToken")
    role = (
        # pyrefly: ignore[implicit-bool]
        _mapping_or_attr(access_token, "role")
        or _mapping_or_attr(auth, "role")  # pyrefly: ignore[implicit-bool]
        or _mapping_or_attr(whoami_info, "role")
    )
    # pyrefly: ignore[implicit-bool]
    return str(role) if role else None


def _parse_s3_uri(dataset_uri: str) -> tuple[str, str]:
    if not dataset_uri.startswith("s3://"):
        raise ValueError(f"dataset_uri must start with s3://: {dataset_uri!r}")
    remainder = dataset_uri[len("s3://") :]
    bucket, separator, key = remainder.partition("/")
    # pyrefly: ignore[implicit-bool]
    if not bucket or not separator or not key:
        raise ValueError(
            f"dataset_uri must be in s3://<bucket>/<key> form: {dataset_uri!r}"
        )
    return bucket, key


def _require_role_arn(settings: TrainingSettings) -> str:
    role_arn = settings.sagemaker_role_arn.strip()
    if not role_arn.startswith("arn:") or ":role/" not in role_arn:
        raise DiagnosticError(
            Diagnostic(
                summary="SageMaker execution role ARN is required",
                field="sagemaker_role_arn",
                value=settings.sagemaker_role_arn,
                expected="arn:aws:iam::<account>:role/<role-name>",
                hints=(
                    "Pass --role-arn ARN or set GUARDIAN_SAGEMAKER_ROLE_ARN.",
                    "The role must be assumable by SageMaker with training/S3 permissions.",
                ),
            )
        )
    return role_arn


def validate_sagemaker_role(
    settings: TrainingSettings,
    session: boto3.Session | None = None,
) -> str:
    """Validate role trust and training permissions via read-only SDK checks."""
    role_arn = _require_role_arn(settings)
    active_session = (
        session if session is not None else boto3.Session(region_name=settings.region)
    )
    try:
        resolved = resolve_and_validate_role(
            provided_role=role_arn,
            role_type="training",
            sagemaker_session=SimpleNamespace(boto_session=active_session),
        )
    except RoleValidationError as exc:
        raise DiagnosticError(
            Diagnostic(
                summary="SageMaker execution role validation failed",
                field="sagemaker_role_arn",
                value=role_arn,
                expected="an existing SageMaker training execution role with required trust/permissions",
                reason=str(exc),
                hints=(
                    "Verify the role ARN, trust policy, and required SageMaker/S3/ECR permissions.",
                    "Check the selected --region matches the role's region.",
                ),
            )
        ) from exc
    except ClientError as exc:
        raise client_error_diagnostic(
            exc,
            operation="resolve_and_validate_role",
            service="iam",
            region=settings.region,
            context={
                "role_arn": role_arn,
            },
            hints=(
                "Verify caller permissions to inspect the execution role.",
            ),
        ) from exc
    except BotoCoreError as exc:
        raise DiagnosticError(
            Diagnostic(
                summary="Unable to validate SageMaker execution role",
                field="sagemaker_role_arn",
                value=role_arn,
                reason=f"{type(exc).__name__}: {exc}",
                hints=(
                    "Check AWS credentials, region, and network access.",
                ),
            )
        ) from exc
    # pyrefly: ignore[unnecessary-type-conversion]
    return str(resolved)


def resolve_aws_identity(
    settings: TrainingSettings,
    session: boto3.Session | None = None,
) -> AwsIdentity:
    """Resolve the AWS identity and verify access to the training S3 bucket."""
    # pyrefly: ignore[unused-call-result]
    _require_role_arn(settings)
    active_session = (
        session if session is not None else boto3.Session(region_name=settings.region)
    )
    # pyrefly: ignore[implicit-bool]
    region = settings.region or getattr(active_session, "region_name", None)
    # pyrefly: ignore[implicit-bool]
    if not region:
        raise DiagnosticError(
            Diagnostic(
                summary="AWS region is required",
                field="region",
                value=settings.region,
                expected="an AWS region code such as us-east-1",
                hints=(
                    "Pass --region REGION, set GUARDIAN_REGION, or configure an AWS default region.",
                ),
            )
        )
    try:
        identity = active_session.client("sts").get_caller_identity()
    except ClientError as exc:
        raise client_error_diagnostic(
            exc,
            operation="sts:GetCallerIdentity",
            service="sts",
            region=region,
            hints=(
                "Refresh AWS credentials (for example: aws login) and retry.",
                "Check the configured AWS profile and region.",
            ),
        ) from exc
    except BotoCoreError as exc:
        raise DiagnosticError(
            Diagnostic(
                summary="Unable to resolve AWS identity",
                field="region",
                value=region,
                reason=f"{type(exc).__name__}: {exc}",
                hints=(
                    "Check AWS credentials, region, and network access.",
                ),
            )
        ) from exc
    account_id = str(identity["Account"])
    caller_arn = str(identity["Arn"])
    # pyrefly: ignore[implicit-bool]
    bucket = settings.s3_bucket or f"sagemaker-{region}-{account_id}"
    s3_client = active_session.client("s3")
    try:
        s3_client.head_bucket(Bucket=bucket)
    except ClientError as exc:
        response = exc.response or {}
        code = str(response.get("Error", {}).get("Code", ""))
        status = response.get("ResponseMetadata", {}).get("HTTPStatusCode")
        if code in _BUCKET_ERROR_CODES or status in _BUCKET_ERROR_STATUS_CODES:
            metadata = (exc.response or {}).get("ResponseMetadata", {})
            raise DiagnosticError(
                Diagnostic(
                    summary="S3 bucket is missing or not accessible",
                    field="s3_bucket",
                    value=bucket,
                    expected=f"an existing S3 bucket accessible in {region}",
                    # pyrefly: ignore[implicit-bool]
                    reason=f"{code or 'ClientError'}: {exc}",
                    hints=(
                        f"Create it with: aws s3 mb s3://{bucket} --region {region}",
                        "Or pass --s3-bucket with an existing bucket the role/caller can access.",
                    ),
                    context={
                        "bucket": bucket,
                        "region": region,
                        # pyrefly: ignore[implicit-bool]
                        "error_code": code or None,
                        "http_status": status,
                        "request_id": metadata.get("RequestId"),
                    },
                )
            ) from exc
        raise client_error_diagnostic(
            exc,
            operation="s3:HeadBucket",
            service="s3",
            region=region,
            context={
                "bucket": bucket,
                "account_id": account_id,
                "caller_arn": caller_arn,
            },
            hints=(
                f"Verify bucket '{bucket}' exists and is accessible in {region}.",
            ),
        ) from exc
    except BotoCoreError as exc:
        raise DiagnosticError(
            Diagnostic(
                summary="Unable to verify S3 bucket access",
                field="s3_bucket",
                value=bucket,
                reason=f"{type(exc).__name__}: {exc}",
                hints=(
                    "Check AWS credentials, region, and network access.",
                ),
            )
        ) from exc
    return AwsIdentity(
        account_id=account_id,
        region=region,
        caller_arn=caller_arn,
        bucket=bucket,
    )


def validate_hf_access(settings: TrainingSettings, token: str) -> None:
    """Verify token access needed by the selected training backend."""
    api = HfApi(token=token)
    try:
        # pyrefly: ignore[partially-unknown-type]
        whoami = api.whoami()
    except Exception as exc:
        raise DiagnosticError(
            Diagnostic(
                summary="Unable to validate Hugging Face token",
                field="hf_token",
                value="<redacted>",
                expected="a valid Hugging Face token with dataset access",
                reason=f"{type(exc).__name__}: {exc}",
                hints=(
                    "Set HF_TOKEN or GUARDIAN_HF_TOKEN to a valid token.",
                    "Check the token has not expired and has access to the dataset.",
                ),
            )
        ) from exc
    # pyrefly: ignore[partially-unknown-type]
    role = _hf_token_role(whoami)
    requires_write = settings.backend is TrainingBackend.MODEL_TRAINER
    if (
        requires_write
        and role is not None
        and role.lower() in _READ_ONLY_HF_ROLES
    ):
        raise DiagnosticError(
            Diagnostic(
                summary="Hugging Face token is read-only",
                field="hf_token",
                value="<redacted>",
                expected="a token with write access for model-trainer output repo uploads",
                reason=f"token role is '{role}'",
                hints=(
                    "Use a write-capable HF token for --backend model-trainer.",
                    "Or use --backend sft-trainer, which only needs dataset read access.",
                ),
            )
        )
    if requires_write:
        try:
            # pyrefly: ignore[unused-call-result]
            api.model_info(settings.base_model)
        except Exception as exc:
            raise DiagnosticError(
                Diagnostic(
                    summary="Unable to access Hugging Face base model",
                    field="base_model",
                    value=settings.base_model,
                    expected="a Hugging Face model/repo ID visible to HF_TOKEN",
                    reason=f"{type(exc).__name__}: {exc}",
                    hints=(
                        "Verify the model ID and HF token access.",
                    ),
                )
            ) from exc
    if settings.dataset_s3_uri is not None:
        return
    try:
        # pyrefly: ignore[unused-call-result]
        api.dataset_info(settings.dataset)
    except Exception as exc:
        raise DiagnosticError(
            Diagnostic(
                summary="Unable to access Hugging Face dataset",
                field="dataset",
                value=settings.dataset,
                expected="a Hugging Face dataset ID visible to HF_TOKEN",
                reason=f"{type(exc).__name__}: {exc}",
                hints=(
                    "Verify the dataset ID and HF token access.",
                ),
            )
        ) from exc


def verify_dataset_s3_uri(
    settings: TrainingSettings,
    aws: AwsIdentity,
    session: boto3.Session | None = None,
) -> int | None:
    """Verify an existing reused S3 training dataset via HeadObject and return its byte size."""
    if settings.dataset_s3_uri is None:
        return None
    bucket, key = _parse_s3_uri(settings.dataset_s3_uri)
    active_session = (
        session if session is not None else boto3.Session(region_name=aws.region)
    )
    try:
        head = active_session.client("s3").head_object(Bucket=bucket, Key=key)
    except ClientError as exc:
        response = exc.response or {}
        code = str(response.get("Error", {}).get("Code", ""))
        status = response.get("ResponseMetadata", {}).get("HTTPStatusCode")
        if code in _BUCKET_ERROR_CODES or code == "NoSuchKey" or status in _BUCKET_ERROR_STATUS_CODES:
            raise DiagnosticError(
                Diagnostic(
                    summary="S3 training dataset object is missing or not accessible",
                    field="dataset_s3_uri",
                    value=settings.dataset_s3_uri,
                    expected=f"an existing non-empty JSONL object accessible in {aws.region}",
                    # pyrefly: ignore[implicit-bool]
                    reason=f"{code or 'ClientError'}: {exc}",
                    hints=(
                        f"Verify the object exists with: aws s3 ls {settings.dataset_s3_uri}",
                        "Or omit --dataset-s3-uri to export and upload the Hugging Face dataset.",
                    ),
                )
            ) from exc
        raise client_error_diagnostic(
            exc,
            operation="s3:HeadObject",
            service="s3",
            region=aws.region,
            context={"dataset_s3_uri": settings.dataset_s3_uri},
            hints=(
                f"Verify s3://{bucket}/{key} exists and is readable.",
            ),
        ) from exc
    except BotoCoreError as exc:
        raise DiagnosticError(
            Diagnostic(
                summary="Unable to inspect S3 training dataset object",
                field="dataset_s3_uri",
                value=settings.dataset_s3_uri,
                reason=f"{type(exc).__name__}: {exc}",
                hints=(
                    "Check AWS credentials, region, and network access.",
                ),
            )
        ) from exc
    raw_length = _mapping_or_attr(head, "ContentLength")
    if isinstance(raw_length, int):
        if raw_length <= 0:
            raise DiagnosticError(
                Diagnostic(
                    summary="S3 training dataset object is empty",
                    field="dataset_s3_uri",
                    value=settings.dataset_s3_uri,
                    expected="a non-empty JSONL dataset object",
                    reason="ContentLength is 0 bytes",
                    hints=(
                        f"Check the uploaded file at {settings.dataset_s3_uri}.",
                    ),
                )
            )
        return raw_length
    return None


def ensure_output_repo(settings: TrainingSettings, token: str) -> None:
    """Create the HF output model repo if needed. Call only after confirmation."""
    api = HfApi(token=token)
    try:
        # pyrefly: ignore[unused-call-result]
        api.create_repo(settings.output_repo, repo_type="model", exist_ok=True)
    except Exception as exc:
        raise DiagnosticError(
            Diagnostic(
                summary="Unable to create or access Hugging Face output repo",
                field="output_repo",
                value=settings.output_repo,
                expected="a writable Hugging Face model repository",
                reason=f"{type(exc).__name__}: {exc}",
                hints=(
                    "Verify HF_TOKEN write access and the output repo name.",
                ),
            )
        ) from exc


def upload_dataset(
    aws: AwsIdentity,
    dataset_uri: str,
    local_path: Path,
    session: boto3.Session | None = None,
) -> None:
    """Upload the exported dataset to S3. Call only after confirmation."""
    bucket, key = _parse_s3_uri(dataset_uri)
    active_session = (
        session if session is not None else boto3.Session(region_name=aws.region)
    )
    try:
        active_session.client("s3").upload_file(str(local_path), bucket, key)
    except ClientError as exc:
        raise client_error_diagnostic(
            exc,
            operation="s3:PutObject",
            service="s3",
            region=aws.region,
            context={
                "bucket": bucket,
                "key": key,
                "local_path": str(local_path),
            },
            hints=(
                "Verify the bucket exists and the caller can write to the prefix.",
            ),
        ) from exc
    except (BotoCoreError, OSError) as exc:
        raise DiagnosticError(
            Diagnostic(
                summary="Unable to upload training dataset to S3",
                field="s3_bucket",
                value=bucket,
                expected=f"writable s3://{bucket}/{key}",
                reason=f"{type(exc).__name__}: {exc}",
                hints=(
                    "Check AWS credentials, bucket permissions, and the local dataset path.",
                ),
            )
        ) from exc
