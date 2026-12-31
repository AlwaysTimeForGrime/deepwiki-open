"""MLflow model-registry reference adapter."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from cerberus_training.adapters.mlflow.client import create_client, wrap_error
from cerberus_training.ports.tracking import TrackingError
from cerberus_training.ports.models import ModelVersionRef


def _registered_model_name(name: str) -> str:
    """Normalize external repo-style model names for MLflow Registry."""
    return name.replace("/", "--").replace(":", "-")


class MlflowModelRegistry:
    """MLflow implementation of Guardian's ModelRegistryPort."""

    def __init__(
        self,
        client: Any | None = None,
        *,
        tracking_uri: str | None = None,
    ) -> None:
        self._client = client if client is not None else create_client(tracking_uri)

    def register_model_version(
        self,
        *,
        name: str,
        source: str,
        run_id: str | None = None,
        description: str | None = None,
        tags: Mapping[str, str] | None = None,
        alias: str | None = None,
    ) -> ModelVersionRef:
        try:
            registered_name = _registered_model_name(name)
            try:
                self._client.get_registered_model(registered_name)
            except Exception:  # pylint: disable=broad-exception-caught
                self._client.create_registered_model(name=registered_name)
            version = self._client.create_model_version(
                name=registered_name,
                source=source,
                run_id=run_id,
                description=description,
                tags=dict(tags) if tags else None,
            )
            version_str = str(version.version)
            if alias:
                self._client.set_registered_model_alias(
                    registered_name, alias, version_str
                )
            return ModelVersionRef(
                name=name,
                version=version_str,
                source=source,
                run_id=run_id,
                alias=alias,
            )
        except TrackingError:
            raise
        except Exception as exc:  # pylint: disable=broad-exception-caught
            raise wrap_error("register MLflow model version", exc) from exc
