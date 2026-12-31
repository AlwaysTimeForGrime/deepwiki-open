"""Shared MLflow client resolution and error helpers for the adapter."""

from __future__ import annotations

import os
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from cerberus_training.ports.tracking import TrackingError


def resolve_cerberus_data_dir(
    *,
    env: Mapping[str, str] | None = None,
    platform: str | None = None,
    home: Path | None = None,
) -> Path:
    """Resolve the OS-native Cerberus local data root (ADR 0021)."""
    environ = env if env is not None else os.environ
    plat = platform if platform is not None else sys.platform
    override = (environ.get("CERBERUS_DATA_DIR") or "").strip()
    if override:
        return Path(override)
    user_home = home if home is not None else Path.home()
    if plat == "win32":
        local_app_data = (environ.get("LOCALAPPDATA") or "").strip()
        base = Path(local_app_data) if local_app_data else user_home / "AppData" / "Local"
        return base / "Cerberus"
    if plat == "darwin":
        return user_home / "Library" / "Application Support" / "Cerberus"
    xdg_data_home = (environ.get("XDG_DATA_HOME") or "").strip()
    base = Path(xdg_data_home) if xdg_data_home else user_home / ".local" / "share"
    return base / "cerberus"


def resolve_tracking_uri(
    tracking_uri: str | None = None,
    *,
    env: Mapping[str, str] | None = None,
    platform: str | None = None,
    home: Path | None = None,
    create_dir: bool = False,
) -> str:
    """Resolve MLflow tracking URI using ADR 0021 precedence."""
    if tracking_uri and tracking_uri.strip():
        return tracking_uri.strip()
    environ = env if env is not None else os.environ
    for key in ("MLFLOW_TRACKING_URI", "GUARDIAN_MLFLOW_TRACKING_URI"):
        value = (environ.get(key) or "").strip()
        if value:
            return value
    mlflow_dir = resolve_cerberus_data_dir(env=environ, platform=platform, home=home) / "mlflow"
    if create_dir:
        mlflow_dir.mkdir(parents=True, exist_ok=True)
    db_path = (mlflow_dir / "mlflow.db").as_posix()
    return f"sqlite:///{db_path}"


# pyrefly: ignore[explicit-any]
def mlflow_module() -> Any:
    """Lazily import the MLflow package and silence its agent hint."""
    os.environ.setdefault("MLFLOW_DISABLE_AGENT_HINT", "1")
    import mlflow  # pylint: disable=import-outside-toplevel

    return mlflow


# pyrefly: ignore[explicit-any]
def create_client(tracking_uri: str | None = None) -> Any:
    """Create an MlflowClient for *tracking_uri* (or the ADR 0021 default store)."""
    os.environ.setdefault("MLFLOW_DISABLE_AGENT_HINT", "1")
    from mlflow.tracking import MlflowClient  # pylint: disable=import-outside-toplevel

    effective_uri = resolve_tracking_uri(tracking_uri, create_dir=True)
    return MlflowClient(tracking_uri=effective_uri)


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
