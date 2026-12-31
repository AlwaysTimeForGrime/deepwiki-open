"""MLflow evaluation dataset/assessment adapter."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from cerberus_training.adapters.mlflow.client import (
    assessment_source,
    create_client,
    mlflow_module,
    wrap_error,
)
from cerberus_training.ports.evaluation import DatasetRef
from cerberus_training.ports.tracing import AssessmentSourceType
from cerberus_training.ports.tracking import RunRef, TrackingError


class MlflowEvaluationData:
    """MLflow implementation of Guardian's EvaluationDataPort."""

    def __init__(
        self,
        client: Any | None = None,
        *,
        tracking_uri: str | None = None,
    ) -> None:
        self._client = client if client is not None else create_client(tracking_uri)
        self._tracking_uri = tracking_uri

    def log_dataset_reference(self, run: RunRef, dataset: DatasetRef) -> None:
        try:
            tags = {
                "guardian.dataset_name": dataset.name,
                "guardian.dataset_source": dataset.source,
            }
            if dataset.split is not None:
                tags["guardian.dataset_split"] = dataset.split
            if dataset.digest is not None:
                tags["guardian.dataset_sha256"] = dataset.digest
            if dataset.bytes is not None:
                tags["guardian.dataset_bytes"] = str(dataset.bytes)
            if dataset.rows is not None:
                tags["guardian.dataset_rows"] = str(dataset.rows)
            for key, value in tags.items():
                self._client.set_tag(run.run_id, key, value)
        except TrackingError:
            raise
        except Exception as exc:  # pylint: disable=broad-exception-caught
            raise wrap_error("log MLflow dataset reference", exc) from exc

    def log_expectation(
        self,
        trace_id: str,
        *,
        name: str,
        value: object,
        source_type: AssessmentSourceType = "CODE",
        source_id: str = "guardian",
        metadata: Mapping[str, object] | None = None,
    ) -> None:
        try:
            mlflow = self._configure_current_store()
            mlflow.log_expectation(
                trace_id=trace_id,
                name=name,
                value=value,
                source=assessment_source(source_type, source_id),
                metadata=dict(metadata) if metadata else None,
            )
        except TrackingError:
            raise
        except Exception as exc:  # pylint: disable=broad-exception-caught
            raise wrap_error("log MLflow expectation", exc) from exc

    def log_feedback(
        self,
        trace_id: str,
        *,
        name: str,
        value: object,
        rationale: str | None = None,
        source_type: AssessmentSourceType = "CODE",
        source_id: str = "guardian",
        metadata: Mapping[str, object] | None = None,
    ) -> None:
        try:
            mlflow = self._configure_current_store()
            mlflow.log_feedback(
                trace_id=trace_id,
                name=name,
                value=value,
                rationale=rationale,
                source=assessment_source(source_type, source_id),
                metadata=dict(metadata) if metadata else None,
            )
        except TrackingError:
            raise
        except Exception as exc:  # pylint: disable=broad-exception-caught
            raise wrap_error("log MLflow feedback", exc) from exc

    # pyrefly: ignore[explicit-any]
    def _configure_current_store(self) -> Any:
        mlflow = mlflow_module()
        if self._tracking_uri:
            mlflow.set_tracking_uri(self._tracking_uri)
        return mlflow
