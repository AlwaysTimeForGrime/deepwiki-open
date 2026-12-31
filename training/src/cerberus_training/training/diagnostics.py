"""Structured, actionable diagnostics for training configuration and provider errors."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field as dataclass_field

from botocore.exceptions import BotoCoreError, ClientError
from huggingface_hub.errors import HfHubHTTPError, HFValidationError
from pydantic import ValidationError

_SECRET_FIELD_PARTS = ("token", "secret", "password", "credential", "key")
_HF_TOKEN_PATTERN = re.compile(r"\bhf_[A-Za-z0-9]{8,}\b")
_ENV_TOKEN_PATTERN = re.compile(
    r"(?i)(HF_TOKEN([\"']?\s*[:=]\s*[\"']?))([^,\"'}\s]+)"
)
_OPENAI_TOKEN_PATTERN = re.compile(
    r"\bsk-(?:proj-|svcacct-|admin-)?[A-Za-z0-9_-]{16,}\b"
)
_BEARER_TOKEN_PATTERN = re.compile(
    r"(?i)\b(Bearer\s+)[A-Za-z0-9._~+/-]{8,}=*"
)
_FIELD_FLAGS: Mapping[str, str] = {
    "backend": "--backend",
    "base_model": "--base-model",
    "output_repo": "--output-repo",
    "output_revision": "--output-revision",
    "epochs": "--epochs",
    "learning_rate": "--lr",
    "batch_size": "--batch-size",
    "gradient_accumulation_steps": "--gradient-accumulation-steps",
    "max_seq_length": "--max-seq-length",
    "completion_only": "--completion-only/--no-completion-only",
    "use_liger_kernel": "--use-liger-kernel/--no-use-liger-kernel",
    "gradient_checkpointing": "--gradient-checkpointing/--no-gradient-checkpointing",
    "save_steps": "--save-steps",
    "dataloader_num_workers": "--dataloader-num-workers",
    "dataset": "--dataset",
    "dataset_s3_uri": "--dataset-s3-uri",
    "max_rows": "--max-rows",
    "seed": "--seed",
    "instance_type": "--instance-type",
    "spot": "--spot/--no-spot",
    "sagemaker_role_arn": "--role-arn",
    "region": "--region",
    "max_run": "--max-run",
    "max_wait": "--max-wait",
    "s3_bucket": "--s3-bucket",
    "s3_prefix": "--s3-prefix",
    "wait": "--wait/--no-wait",
    "export_gguf": "--export-gguf/--no-export-gguf",
    "quant": "--quant",
    "model_package_group": "--model-package-group",
    "sft_compute": "--sft-compute",
    "sft_training_type": "--sft-training-type",
    "accept_eula": "--accept-eula/--no-accept-eula",
    "hf_token": "HF_TOKEN",
}


def is_secret_field(name: object) -> bool:
    """Return whether a field name likely contains a secret value."""
    lowered = str(name).lower()
    return any(part in lowered for part in _SECRET_FIELD_PARTS)


def redact_value(name: object, value: object) -> object:
    """Redact values for secret-looking fields and recursively for mappings."""
    if is_secret_field(name):
        return "<redacted>"
    if isinstance(value, Mapping):
        return {
            # pyrefly: ignore[unknown-argument-type]
            key: redact_value(key, item)
            # pyrefly: ignore[partially-unknown-type, unknown-variable-type]
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        # pyrefly: ignore[unknown-argument-type, unknown-variable-type]
        return [redact_value(name, item) for item in value]
    return value


def _value_text(value: object) -> str:
    if isinstance(value, str):
        return repr(value)
    return repr(value)


def redact_text(text: str) -> str:
    """Redact token-like values from free-form provider error messages."""
    redacted = _ENV_TOKEN_PATTERN.sub(r"\1<redacted>", text)
    redacted = _HF_TOKEN_PATTERN.sub("<redacted>", redacted)
    redacted = _OPENAI_TOKEN_PATTERN.sub("<redacted>", redacted)
    return _BEARER_TOKEN_PATTERN.sub(r"\1<redacted>", redacted)


@dataclass(frozen=True)
class Diagnostic:
    """One user-actionable error with expected value, hints, and safe context."""

    summary: str
    field: str | None = None
    value: object | None = None
    expected: str | None = None
    reason: str | None = None
    hints: tuple[str, ...] = ()
    context: Mapping[str, object] = dataclass_field(default_factory=dict)

    def __str__(self) -> str:
        lines = [redact_text(self.summary)]
        # pyrefly: ignore[implicit-bool]
        if self.field:
            lines.append(f"  field: {self.field}")
        if self.value is not None:
            lines.append(f"  supplied: {_value_text(self.value)}")
        # pyrefly: ignore[implicit-bool]
        if self.expected:
            lines.append(f"  expected: {redact_text(self.expected)}")
        # pyrefly: ignore[implicit-bool]
        if self.reason:
            lines.append(f"  reason: {redact_text(self.reason)}")
        for key, value in sorted(self.context.items()):
            if value is not None and value != "":
                text = redact_text(str(value))
                if is_secret_field(key):
                    text = "<redacted>"
                lines.append(f"  {key}: {text}")
        for hint in self.hints:
            lines.append(f"  hint: {redact_text(hint)}")
        return "\n".join(lines)


class DiagnosticError(ValueError):
    """An exception carrying a structured Diagnostic."""

    def __init__(self, diagnostic: Diagnostic) -> None:
        super().__init__(str(diagnostic))
        self.diagnostic = diagnostic


def diagnostic_flag(field_name: str | None) -> str | None:
    """Return the CLI flag and env setting hint for a settings field."""
    # pyrefly: ignore[implicit-bool]
    if not field_name:
        return None
    flag = _FIELD_FLAGS.get(field_name)
    # pyrefly: ignore[implicit-bool]
    if not flag:
        return None
    if field_name == "hf_token":
        return flag
    return f"{flag} (or GUARDIAN_{field_name.upper()})"


def validation_error_message(exc: ValidationError) -> str:
    """Convert Pydantic validation failures into field-focused diagnostics."""
    problems: list[str] = []
    for error in exc.errors():
        loc = ".".join(str(part) for part in error.get("loc", ()))
        # pyrefly: ignore[implicit-bool]
        field_name = loc.split(".")[0] if loc else None
        value = error.get("input")
        # pyrefly: ignore[implicit-bool]
        safe_value = redact_value(field_name or "", value)
        reason = str(error.get("msg", "invalid value"))
        if reason.startswith("Value error, "):
            reason = reason[len("Value error, ") :]
        reason = redact_text(reason)
        # pyrefly: ignore[implicit-bool]
        lines = [f"Invalid training argument: {field_name or 'settings'}"]
        if value is not None:
            lines.append(f"  supplied: {_value_text(safe_value)}")
        lines.append(f"  reason: {reason}")
        flag = diagnostic_flag(field_name)
        # pyrefly: ignore[implicit-bool]
        if flag:
            lines.append(f"  hint: pass a valid value with {flag}")
        problems.append("\n".join(lines))
    # pyrefly: ignore[implicit-bool]
    return "\n\n".join(problems) if problems else str(exc)


def client_error_diagnostic(
    exc: ClientError,
    *,
    operation: str,
    service: str,
    region: str | None = None,
    context: Mapping[str, object] | None = None,
    hints: Iterable[str] = (),
) -> DiagnosticError:
    """Build a diagnostic preserving AWS error code, message, and request ID."""
    response = exc.response or {}
    error = response.get("Error", {})
    code = str(error.get("Code", "") or "Unknown")
    message = str(error.get("Message", "") or exc)
    message = redact_text(message)
    metadata = response.get("ResponseMetadata", {})
    request_id = str(metadata.get("RequestId", "") or "")
    status = metadata.get("HTTPStatusCode")
    detail_context: dict[str, object] = {
        "service": service,
        "operation": operation,
    }
    # pyrefly: ignore[implicit-bool]
    if code:
        detail_context["error_code"] = code
    if status is not None:
        detail_context["http_status"] = status
    # pyrefly: ignore[implicit-bool]
    if request_id:
        detail_context["request_id"] = request_id
    # pyrefly: ignore[implicit-bool]
    if region:
        detail_context["region"] = region
    # pyrefly: ignore[implicit-bool]
    for key, value in (context or {}).items():
        if value is not None and value != "":
            detail_context[key] = redact_value(key, value)
    diagnostic_hints = list(hints)
    if code in {"AccessDenied", "AccessDeniedException", "UnauthorizedOperation"}:
        diagnostic_hints.append(
            "Verify the caller and execution role IAM permissions for this resource."
        )
    elif code in {"ExpiredToken", "InvalidClientTokenId", "TokenRefreshRequired"}:
        diagnostic_hints.append(
            "Refresh expired AWS credentials (for example: aws login) and retry."
        )
    elif code in {"NoSuchBucket", "NotFound", "ResourceNotFound", "ResourceNotFoundException"}:
        diagnostic_hints.append(
            "Check the resource name and region; create missing resources or pass an existing one."
        )
    return DiagnosticError(
        Diagnostic(
            summary=f"AWS {service} request failed ({operation})",
            expected="successful AWS API call",
            reason=f"{code}: {message}",
            hints=tuple(diagnostic_hints),
            context=detail_context,
        )
    )


def format_exception(exc: BaseException) -> str:
    """Format an exception for the CLI error panel with useful diagnostic data."""
    if isinstance(exc, DiagnosticError):
        return str(exc)
    if isinstance(exc, ValidationError):
        return validation_error_message(exc)
    if isinstance(exc, ClientError):
        return str(
            client_error_diagnostic(exc, operation="unknown", service="aws")
        )
    if isinstance(exc, (HfHubHTTPError, HFValidationError)):
        lines = [f"Hugging Face request failed: {type(exc).__name__}"]
        status = getattr(getattr(exc, "response", None), "status_code", None)
        if status is not None:
            lines.append(f"  http_status: {status}")
        lines.append(f"  reason: {redact_text(str(exc))}")
        lines.append(
            "  hint: check HF_TOKEN permissions, the dataset/model id, and Hugging Face access"
        )
        return "\n".join(lines)
    if isinstance(exc, BotoCoreError):
        lines = [
            f"AWS request failed: {type(exc).__name__}",
            f"  reason: {redact_text(str(exc))}",
        ]
        lines.append(
            "  hint: check AWS credentials, network access, selected region, and service config"
        )
        return "\n".join(lines)
    return redact_text(str(exc))
