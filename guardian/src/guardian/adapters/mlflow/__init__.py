"""Local-first MLflow adapter for Guardian's tracking ports."""

from __future__ import annotations

from dataclasses import dataclass

from guardian.adapters.mlflow.client import create_client
from guardian.adapters.mlflow.evaluation import MlflowEvaluationData
from guardian.adapters.mlflow.models import MlflowModelRegistry
from guardian.adapters.mlflow.prompts import MlflowPrompts
from guardian.adapters.mlflow.tracing import MlflowTracing
from guardian.adapters.mlflow.tracking import MlflowRunTracking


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
    client = create_client(tracking_uri)
    return MlflowPlatform(
        runs=MlflowRunTracking(client, tracking_uri=tracking_uri),
        tracing=MlflowTracing(tracking_uri=tracking_uri),
        prompts=MlflowPrompts(client, tracking_uri=tracking_uri),
        models=MlflowModelRegistry(client, tracking_uri=tracking_uri),
        evaluation=MlflowEvaluationData(client, tracking_uri=tracking_uri),
    )
