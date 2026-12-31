"""Tests for structured diagnostics and provider-error formatting."""

from __future__ import annotations

from botocore.exceptions import ClientError, EndpointConnectionError
from pydantic import ValidationError

from cerberus_training.training.config import TrainingSettings
from cerberus_training.training.diagnostics import (
    Diagnostic,
    DiagnosticError,
    client_error_diagnostic,
    format_exception,
    validation_error_message,
)


def test_validation_error_message_names_field_value_reason_and_flag() -> None:
    message = ""
    try:
        TrainingSettings(_env_file=None, max_seq_length=10)
    except ValidationError as exc:
        message = validation_error_message(exc)
    else:  # pragma: no cover
        raise AssertionError("expected ValidationError")
    assert "max_seq_length" in message
    assert "10" in message
    assert "--max-seq-length" in message
    assert "greater than or equal to 128" in message


def test_validation_error_message_redacts_secret_values() -> None:
    message = ""
    try:
        TrainingSettings(_env_file=None, hf_token=123)  # type: ignore[arg-type]
    except ValidationError as exc:
        message = validation_error_message(exc)
    else:  # pragma: no cover
        raise AssertionError("expected ValidationError")
    # Secret-looking fields are never rendered with their raw input value.
    assert "123" not in message or "<redacted>" in message
    assert "hf_token" in message


def test_client_error_diagnostic_includes_aws_context_and_hints() -> None:
    exc = ClientError(
        {
            "Error": {"Code": "AccessDeniedException", "Message": "no access"},
            "ResponseMetadata": {
                "RequestId": "req-abc",
                "HTTPStatusCode": 400,
            },
        },
        "CreateTrainingJob",
    )
    diagnostic = client_error_diagnostic(
        exc,
        operation="sagemaker:CreateTrainingJob",
        service="sagemaker",
        region="us-east-1",
        context={"base_model": "hub-model"},
    )
    assert isinstance(diagnostic, DiagnosticError)
    text = str(diagnostic)
    assert "AccessDeniedException" in text
    assert "no access" in text
    assert "operation: sagemaker:CreateTrainingJob" in text
    assert "request_id: req-abc" in text
    assert "http_status: 400" in text
    assert "base_model: hub-model" in text
    assert "IAM permissions" in text


def test_aws_environment_validation_error_redacts_hf_token() -> None:
    secret = "hf_verysecretliveenvironmenttoken123456"
    exc = ClientError(
        {
            "Error": {
                "Code": "ValidationException",
                "Message": (
                    "Value '{HF_TOKEN="
                    + secret
                    + ", HF_HUB_DISABLE_TELEMETRY=1}' at 'environment' failed "
                    "to satisfy constraint: Map value must satisfy constraint: "
                    "[Member must have length less than or equal to 512]"
                ),
            },
            "ResponseMetadata": {
                "RequestId": "req-env",
                "HTTPStatusCode": 400,
            },
        },
        "CreateTrainingJob",
    )
    diagnostic = client_error_diagnostic(
        exc,
        operation="sagemaker:CreateTrainingJob",
        service="sagemaker",
        region="us-east-1",
    )
    text = str(diagnostic)
    assert secret not in text
    assert "hf_verysecretliveenvironmenttoken123456" not in text
    assert "HF_TOKEN=<redacted>" in text
    assert "HF_HUB_DISABLE_TELEMETRY=1" in text
    assert "ValidationException" in text
    assert "length less than or equal to 512" in text


def test_format_exception_handles_diagnostics_and_botocore_errors() -> None:
    diag = DiagnosticError(Diagnostic(summary="bad input", field="region", value="east-us-1"))
    assert "bad input" in format_exception(diag)
    endpoint = EndpointConnectionError(endpoint_url="https://sts.east-us-1.amazonaws.com/")
    text = format_exception(endpoint)
    assert "AWS request failed" in text
    assert "EndpointConnectionError" in text
    assert "network" in text


def test_format_exception_wraps_validation_without_raw_pydantic_url_noise() -> None:
    text = ""
    try:
        TrainingSettings(_env_file=None, region="east-us-1")
    except ValidationError as exc:
        text = format_exception(exc)
    assert "east-us-1" in text
    assert "not a valid AWS region code" in text
    assert "--region" in text



def test_redact_text_masks_openai_keys_and_bearer_tokens() -> None:
    from cerberus_training.training.diagnostics import redact_text

    secret = "sk-proj-supersecretkey1234567890"
    text = f"failed with key {secret} and Authorization: Bearer abcdefghijklmnop"
    redacted = redact_text(text)
    assert secret not in redacted
    assert "abcdefghijklmnop" not in redacted
    assert "<redacted>" in redacted
