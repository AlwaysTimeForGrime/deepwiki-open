"""Botocore-boundary test helpers using real AWS SDK clients and serializers.

Only the HTTP/service boundary is simulated (the same event hook point used by
botocore's Stubber). Real boto3 clients, botocore serializers, and real
SageMaker SDK request/resource objects are exercised.
"""

from __future__ import annotations

import io
import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

import boto3
import httpx2
from botocore.awsrequest import AWSResponse
from huggingface_hub.utils import _http as hf_http


def _http_ok() -> AWSResponse:
    return AWSResponse(None, 200, {}, None)


def _stream(data: object) -> io.BytesIO:
    if isinstance(data, bytes):
        return io.BytesIO(data)
    if isinstance(data, str):
        return io.BytesIO(data.encode("utf-8"))
    return io.BytesIO(json.dumps(data).encode("utf-8"))


class HfHttpBoundary:
    """HTTP-boundary mock for huggingface_hub using httpx2.MockTransport."""

    def __init__(self, *, role: str = "write") -> None:
        self.role = role
        self.calls: list[tuple[str, str]] = []
        self.fail: dict[str, tuple[int, str]] = {}

    def handler(self, request: httpx2.Request) -> httpx2.Response:
        self.calls.append((request.method, request.url.path))
        endpoint = request.url.path
        for key, (status, message) in self.fail.items():
            if key in endpoint:
                return httpx2.Response(
                    status, json={"error": message}, request=request
                )
        if endpoint == "/api/whoami-v2":
            if self.role == "unauthorized":
                return httpx2.Response(
                    401, json={"error": "Invalid credentials"}, request=request
                )
            return httpx2.Response(
                200,
                json={
                    "type": "user",
                    "id": "user-1",
                    "name": "tester",
                    "fullname": "Tester",
                    "isPro": False,
                    "avatarUrl": "https://example.invalid/a.png",
                    "auth": {
                        "type": "access_token",
                        "accessToken": {
                            "displayName": "test-token",
                            "role": self.role,
                            "createdAt": "2026-01-01T00:00:00Z",
                        },
                    },
                },
                request=request,
            )
        if endpoint.startswith("/api/models/"):
            repo_id = endpoint[len("/api/models/") :]
            return httpx2.Response(
                200, json={"id": repo_id}, request=request
            )
        if endpoint.startswith("/api/datasets/"):
            repo_id = endpoint[len("/api/datasets/") :]
            return httpx2.Response(
                200, json={"id": repo_id}, request=request
            )
        if endpoint == "/api/repos/create":
            return httpx2.Response(
                200,
                json={"url": "https://huggingface.co/Janat96/guardian-qwen-latin-sft"},
                request=request,
            )
        return httpx2.Response(
            404, json={"error": f"unhandled {endpoint}"}, request=request
        )

    def __enter__(self) -> "HfHttpBoundary":
        factory = lambda: httpx2.Client(  # noqa: E731
            transport=httpx2.MockTransport(self.handler),
            follow_redirects=True,
        )
        hf_http.set_client_factory(factory)
        return self

    def __exit__(self, *exc_info: object) -> None:
        hf_http.set_client_factory(hf_http.default_client_factory)


@dataclass(frozen=True)
class RecordedCall:
    service: str
    operation: str
    params: dict[str, Any]
    request: dict[str, Any]


def training_job_response(
    *,
    name: str = "test-training-job",
    status: str = "Completed",
    secondary_status: str = "Completed",
    failure_reason: str = "",
    training_seconds: int = 12,
    billable_seconds: int = 12,
    output_model_package_arn: str | None = None,
    region: str = "us-east-1",
    account_id: str = "123456789012",
) -> dict[str, Any]:
    """Return a valid DescribeTrainingJob response for SDK resource tests."""
    response: dict[str, Any] = {
        "TrainingJobName": name,
        "TrainingJobArn": (
            f"arn:aws:sagemaker:{region}:{account_id}:training-job/{name}"
        ),
        "TrainingJobStatus": status,
        "SecondaryStatus": secondary_status,
        "TrainingTimeInSeconds": training_seconds,
        "BillableTimeInSeconds": billable_seconds,
        "CreationTime": "2026-01-01T00:00:00Z",
        "TrainingStartTime": "2026-01-01T00:01:00Z",
        "TrainingEndTime": "2026-01-01T00:01:12Z",
        "InputDataConfig": [],
        "OutputDataConfig": {"S3OutputPath": "s3://my-bucket/output"},
        "AlgorithmSpecification": {
            "TrainingImage": "image",
            "TrainingInputMode": "File",
        },
        "RoleArn": f"arn:aws:iam::{account_id}:role/SageMakerRole",
        "ResourceConfig": {
            "InstanceType": "ml.g5.xlarge",
            "InstanceCount": 1,
            "VolumeSizeInGB": 30,
        },
        "StoppingCondition": {
            "MaxRuntimeInSeconds": 1800,
            "MaxWaitTimeInSeconds": 3600,
        },
        "ModelArtifacts": {
            "S3ModelArtifacts": "s3://my-bucket/output/model.tar.gz"
        },
    }
    if failure_reason:
        response["FailureReason"] = failure_reason
    if output_model_package_arn:
        response["OutputModelPackageArn"] = output_model_package_arn
    return response


def hub_model_response(
    *,
    name: str = "huggingface-llm-qwen2-5-7b-instruct",
    region: str = "us-east-1",
    account_id: str = "123456789012",
    gated: bool = False,
    recipes: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Return a realistic DescribeHubContent response for an SFT model."""
    recipe_collection = recipes or [
        {
            "CustomizationTechnique": "SFT",
            "TrainingType": "LORA",
            "Peft": "LORA",
            "SequenceLength": "2K",
            "SmtjRecipeTemplateS3Uri": "s3://sagemaker-recipes/sft-lora.yaml",
            "SmtjOverrideParamsS3Uri": "",
        },
        {
            "CustomizationTechnique": "SFT",
            "TrainingType": "FULL",
            "SequenceLength": "2K",
            "SmtjRecipeTemplateS3Uri": "s3://sagemaker-recipes/sft-full.yaml",
            "SmtjOverrideParamsS3Uri": "",
        },
    ]
    document = {
        "GatedBucket": gated,
        "RecipeCollection": recipe_collection,
    }
    return {
        "HubContentArn": (
            f"arn:aws:sagemaker:{region}:{account_id}:hub-content/"
            f"SageMakerPublicHub/Model/{name}/1.0.0"
        ),
        "HubContentName": name,
        "HubContentVersion": "1.0.0",
        "HubContentType": "Model",
        "HubName": "SageMakerPublicHub",
        "HubContentDocument": json.dumps(document),
        "HubContentDescription": "test model",
        "HubContentStatus": "Available",
        "CreationTime": "2026-01-01T00:00:00Z",
        "LastModifiedTime": "2026-01-01T00:00:00Z",
    }


class BoundaryBotoSession(boto3.session.Session):
    """Real boto3 Session whose clients respond at the botocore event boundary."""

    def __init__(
        self,
        *,
        region_name: str = "us-east-1",
        account_id: str = "123456789012",
        responses: Mapping[tuple[str, str], Any] | None = None,
        default_hub_model: str = "huggingface-llm-qwen2-5-7b-instruct",
    ) -> None:
        self._explicit_region = region_name
        super().__init__(
            aws_access_key_id="testing",
            aws_secret_access_key="testing",
            aws_session_token="testing",
            region_name=region_name,
        )
        self.account_id = account_id
        self.calls: list[RecordedCall] = []
        self.responses: dict[tuple[str, str], Any] = (
            responses if responses is not None else {}
        )
        self.default_hub_model = default_hub_model
        self.clients: dict[str, Any] = {}

    @property
    def region_name(self) -> str:
        return self._explicit_region

    def add_response(self, service: str, operation: str, response: Any) -> None:
        """Register a canned response for a service operation."""
        self.responses[(service, operation)] = response

    def client(self, service_name: str, *args: Any, **kwargs: Any):  # type: ignore[override]
        kwargs.setdefault("region_name", self.region_name)
        client = super().client(service_name, *args, **kwargs)
        client.meta.events.register_first(
            "before-parameter-build.*.*",
            self._capture_input_params,
        )
        client.meta.events.register_first(
            "before-call.*.*",
            self._make_before_call_handler(service_name),
        )
        self.clients[service_name] = client
        return client

    def _capture_input_params(self, model, params, context, **kwargs) -> None:
        del model, kwargs
        context["_boundary_input_params"] = dict(params)

    def _make_before_call_handler(self, service_name: str):
        def handle(model, params, context, **kwargs):
            del kwargs
            operation = model.name
            api_params = dict(context.get("_boundary_input_params", {}))
            request = dict(params)
            self.calls.append(
                RecordedCall(
                    service=service_name,
                    operation=operation,
                    params=api_params,
                    request=request,
                )
            )
            response = self._response_for(service_name, operation, api_params)
            return _http_ok(), response

        return handle

    def _response_for(
        self,
        service: str,
        operation: str,
        params: Mapping[str, Any],
    ) -> dict[str, Any]:
        override = self.responses.get((service, operation))
        if callable(override):
            return override(params)
        if override is not None:
            return override
        if (service, operation) in {
            ("sts", "GetCallerIdentity"),
        }:
            account = self.account_id
            return {
                "UserId": "AIDATESTING",
                "Account": account,
                "Arn": f"arn:aws:iam::{account}:user/tester",
            }
        if service == "iam" and operation == "SimulatePrincipalPolicy":
            return {"EvaluationResults": [], "IsTruncated": False}
        if service == "iam" and operation == "GetRole":
            role_name = str(params.get("RoleName") or "SageMakerRole")
            trust = {
                "Version": "2012-10-17",
                "Statement": [
                    {
                        "Effect": "Allow",
                        "Principal": {"Service": "sagemaker.amazonaws.com"},
                        "Action": "sts:AssumeRole",
                    }
                ],
            }
            return {
                "Role": {
                    "Path": "/",
                    "RoleName": role_name,
                    "RoleId": "AROATESTING",
                    "Arn": f"arn:aws:iam::{self.account_id}:role/{role_name}",
                    "CreateDate": "2026-01-01T00:00:00Z",
                    "AssumeRolePolicyDocument": json.dumps(trust),
                    "MaxSessionDuration": 3600,
                }
            }
        if service == "sagemaker" and operation == "ListMlflowApps":
            return {"Summaries": []}
        if service == "sagemaker" and operation == "CreateTrainingJob":
            job_name = str(params.get("TrainingJobName") or "test-training-job")
            return {
                "TrainingJobArn": (
                    f"arn:aws:sagemaker:{self.region_name}:{self.account_id}:"
                    f"training-job/{job_name}"
                ),
                "TrainingJobName": job_name,
            }
        if service == "sagemaker" and operation == "DescribeTrainingJob":
            job_name = str(params.get("TrainingJobName") or "test-training-job")
            return training_job_response(
                name=job_name,
                region=self.region_name,
                account_id=self.account_id,
            )
        if service == "sagemaker" and operation == "DescribeHubContent":
            name = str(params.get("HubContentName") or self.default_hub_model)
            return hub_model_response(
                name=name,
                region=self.region_name,
                account_id=self.account_id,
            )
        if service == "sagemaker" and operation == "DescribeModelPackageGroup":
            name = str(params.get("ModelPackageGroupName") or "guardian-sft-models")
            return {
                "ModelPackageGroupName": name,
                "ModelPackageGroupArn": (
                    f"arn:aws:sagemaker:{self.region_name}:{self.account_id}:"
                    f"model-package-group/{name}"
                ),
                "ModelPackageGroupStatus": "Completed",
                "CreationTime": "2026-01-01T00:00:00Z",
                "CreatedBy": {"UserProfileName": "tester"},
            }
        if service == "sagemaker" and operation == "CreateModelPackageGroup":
            name = str(params.get("ModelPackageGroupName") or "guardian-sft-models")
            return {
                "ModelPackageGroupArn": (
                    f"arn:aws:sagemaker:{self.region_name}:{self.account_id}:"
                    f"model-package-group/{name}"
                )
            }
        if service == "s3" and operation == "ListBuckets":
            return {
                "Buckets": [
                    {"Name": f"sagemaker-{self.region_name}-{self.account_id}"},
                    {"Name": "my-bucket"},
                ],
                "Owner": {"ID": "canonical"},
            }
        if service == "s3" and operation in {"HeadBucket", "HeadObject"}:
            return {"ContentLength": 2, "ContentType": "application/octet-stream"}
        if service == "s3" and operation == "ListObjectsV2":
            bucket = str(params.get("Bucket") or "")
            prefix = str(params.get("Prefix") or "")
            return {
                "IsTruncated": False,
                "KeyCount": 1,
                "MaxKeys": 1000,
                "Name": bucket,
                "Prefix": prefix,
                "Contents": [{"Key": prefix or "object", "Size": 1}],
            }
        if service == "s3" and operation == "GetObject":
            body = self.responses.get(("s3", "GetObjectBody"), {})
            return {
                "Body": _stream(body),
                "ContentLength": len(str(body)),
                "ContentType": "application/octet-stream",
            }
        if service == "s3" and operation in {"PutObject", "UploadPart"}:
            return {"ETag": '"test-etag"'}
        if service == "s3" and operation == "CreateMultipartUpload":
            return {"UploadId": "test-upload-id", "Bucket": params.get("Bucket")}
        if service == "s3" and operation == "CompleteMultipartUpload":
            return {
                "Key": params.get("Key"),
                "Bucket": params.get("Bucket"),
                "ETag": '"test-etag"',
            }
        raise AssertionError(
            f"Unhandled botocore boundary call: {service}:{operation} params={params!r}"
        )

    def operations(self) -> list[tuple[str, str]]:
        """Return the recorded service/operation sequence."""
        return [(call.service, call.operation) for call in self.calls]

    def calls_to(self, service: str, operation: str) -> list[dict[str, Any]]:
        """Return recorded API params for a service operation."""
        return [
            call.params
            for call in self.calls
            if call.service == service and call.operation == operation
        ]

    def requests_to(self, service: str, operation: str) -> list[dict[str, Any]]:
        """Return recorded serialized request dicts for a service operation."""
        return [
            call.request
            for call in self.calls
            if call.service == service and call.operation == operation
        ]
