"""Shared MLflow client resolution and error helpers for the adapter."""

from __future__ import annotations

import os
from typing import Any
from urllib.parse import urlparse

from cerberus_training.ports.tracking import TrackingError


# pyrefly: ignore[explicit-any]
def mlflow_module() -> Any:
    """Lazily import the MLflow package and silence its agent hint."""
    os.environ.setdefault("MLFLOW_DISABLE_AGENT_HINT", "1")
    import mlflow  # pylint: disable=import-outside-toplevel

    return mlflow


# pyrefly: ignore[explicit-any]
def create_client(tracking_uri: str | None = None) -> Any:
    """Create an MlflowClient for *tracking_uri* (or MLflow's default)."""
    os.environ.setdefault("MLFLOW_DISABLE_AGENT_HINT", "1")
    from mlflow.tracking import MlflowClient  # pylint: disable=import-outside-toplevel

    if tracking_uri:
        return MlflowClient(tracking_uri=tracking_uri)
    return MlflowClient()


def sanitize_uri(uri: str | None) -> str | None:
    """Remove userinfo from a tracking URI before logging or error messages."""
    if not uri:
        return uri
    parsed = urlparse(uri)
    if parsed.scheme in ("http", "https") and ("@" in parsed.netloc):
        host = parsed.netloc.rsplit("@", 1)[-1]
        return parsed._replace(netloc=host).geturl()
    return uri


def assessment_source(source_type: str, source_id: str) -> Any:
    """Build an MLflow AssessmentSource lazily."""
    os.environ.setdefault("MLFLOW_DISABLE_AGENT_HINT", "1")
    from mlflow.entities import AssessmentSource  # pylint: disable=import-outside-toplevel

    return AssessmentSource(source_type=source_type, source_id=source_id)


def redact_error_text(text: str) -> str:
    """Redact token-like content from an adapter error message."""
    from cerberus_training.training.diagnostics import redact_text  # pylint: disable=import-outside-toplevel

    try:
        return redact_text(text)
    except Exception:  # pylint: disable=broad-exception-caught
        return text


def wrap_error(operation: str, exc: Exception) -> TrackingError:
    """Wrap a provider exception in Guardian's typed tracking error."""
    return TrackingError(f"{operation} failed: {redact_error_text(str(exc))}")


# pyrefly: ignore[explicit-any]
def experiment_id(
    client: Any, experiment: str, *, create: bool = False
) -> str | None:
    """Resolve an experiment name to an id, optionally creating it."""
    existing = client.get_experiment_by_name(experiment)
    if existing is not None:
        return str(existing.experiment_id)
    if not create:
        return None
    return str(client.create_experiment(experiment))
