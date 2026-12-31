"""Local-first MLflow adapter for Guardian's tracking ports."""

from __future__ import annotations

from dataclasses import dataclass

from cerberus_training.adapters.mlflow.client import (
    create_client,
    resolve_tracking_uri,
)
from cerberus_training.adapters.mlflow.evaluation import MlflowEvaluationData
from cerberus_training.adapters.mlflow.models import MlflowModelRegistry
from cerberus_training.adapters.mlflow.prompts import MlflowPrompts
from cerberus_training.adapters.mlflow.tracing import MlflowTracing
from cerberus_training.adapters.mlflow.tracking import MlflowRunTracking


@dataclass(frozen=True)
class MlflowPlatform:
    """Bundle of MLflow-backed Guardian tracking adapters."""

    runs: MlflowRunTracking
    tracing: MlflowTracing
    prompts: MlflowPrompts
    models: MlflowModelRegistry
    evaluation: MlflowEvaluationData


def build_mlflow_platform(tracking_uri: str | None = None) -> MlflowPlatform:
    """Build one shared-client MLflow platform for the given tracking URI."""
    effective_uri = resolve_tracking_uri(tracking_uri, create_dir=True)
    client = create_client(effective_uri)
    return MlflowPlatform(
        runs=MlflowRunTracking(client, tracking_uri=effective_uri),
        tracing=MlflowTracing(tracking_uri=effective_uri),
        prompts=MlflowPrompts(client, tracking_uri=effective_uri),
        models=MlflowModelRegistry(client, tracking_uri=effective_uri),
        evaluation=MlflowEvaluationData(client, tracking_uri=effective_uri),
    )
