"""No-op tracking adapters implementing Guardian ports for disabled/offline use."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from cerberus_training.ports.evaluation import DatasetRef
from cerberus_training.ports.models import ModelRegistryPort, ModelVersionRef
from cerberus_training.ports.prompts import PromptPort, PromptRef
from cerberus_training.ports.tracking import RunRef, RunTrackingPort
from cerberus_training.ports.tracing import TraceRecord, TracingPort


class NoopRunTracking(RunTrackingPort):
    """Null Object implementation for run tracking."""

    def start_run(
        self,
        *,
        experiment: str,
        run_name: str,
        tags: Mapping[str, str] | None = None,
    ) -> RunRef | None:
        del experiment, run_name, tags
        return None

    def find_run_by_tag(
        self, experiment: str, key: str, value: str
    ) -> RunRef | None:
        del experiment, key, value
        return None

    def log_params(self, run: RunRef, params: Mapping[str, object]) -> None:
        del run, params

    def log_metrics(self, run: RunRef, metrics: Mapping[str, float]) -> None:
        del run, metrics

    def log_tags(self, run: RunRef, tags: Mapping[str, str]) -> None:
        del run, tags

    def log_artifacts(
        self, run: RunRef, artifacts: Sequence[Path | str]
    ) -> None:
        del run, artifacts

    def terminate_run(self, run: RunRef, status: str = "FINISHED") -> None:
        del run, status


class NoopTracing(TracingPort):
    """Null Object implementation for tracing."""

    def emit_trace(self, *, experiment: str, trace: TraceRecord) -> str | None:
        del experiment, trace
        return None

    def flush_traces(self) -> None:
        return

    def log_expectation(
        self,
        trace_id: str,
        *,
        name: str,
        value: object,
        source_type: str = "CODE",
        source_id: str = "guardian",
        metadata: Mapping[str, object] | None = None,
    ) -> None:
        del trace_id, name, value, source_type, source_id, metadata

    def log_feedback(
        self,
        trace_id: str,
        *,
        name: str,
        value: object,
        rationale: str | None = None,
        source_type: str = "CODE",
        source_id: str = "guardian",
        metadata: Mapping[str, object] | None = None,
    ) -> None:
        del trace_id, name, value, rationale, source_type, source_id, metadata


class NoopPrompts(PromptPort):
    """Null Object implementation for prompt registry."""

    def ensure_prompt(
        self,
        *,
        name: str,
        template: str,
        commit_message: str | None = None,
        tags: Mapping[str, str] | None = None,
        alias: str | None = None,
        experiment: str | None = None,
    ) -> PromptRef | None:
        del name, template, commit_message, tags, alias, experiment
        return None

    def load_prompt(
        self,
        name: str,
        *,
        version: str | int | None = None,
        alias: str | None = None,
    ) -> PromptRef | None:
        del name, version, alias
        return None


class NoopModelRegistry(ModelRegistryPort):
    """Null Object implementation for model registry."""

    def register_model_version(
        self,
        *,
        name: str,
        source: str,
        run_id: str | None = None,
        description: str | None = None,
        tags: Mapping[str, str] | None = None,
        alias: str | None = None,
    ) -> ModelVersionRef | None:
        del name, source, run_id, description, tags, alias
        return None


class NoopEvaluationData:
    """Null Object implementation for evaluation dataset/assessment logging."""

    def log_dataset_reference(self, run: RunRef, dataset: DatasetRef) -> None:
        del run, dataset

    def log_expectation(
        self,
        trace_id: str,
        *,
        name: str,
        value: object,
        source_type: str = "CODE",
        source_id: str = "guardian",
        metadata: Mapping[str, object] | None = None,
    ) -> None:
        del trace_id, name, value, source_type, source_id, metadata

    def log_feedback(
        self,
        trace_id: str,
        *,
        name: str,
        value: object,
        rationale: str | None = None,
        source_type: str = "CODE",
        source_id: str = "guardian",
        metadata: Mapping[str, object] | None = None,
    ) -> None:
        del trace_id, name, value, rationale, source_type, source_id, metadata


@dataclass(frozen=True)
class NoopPlatform:
    """Null Object bundle satisfying the composite tracking platform."""

    runs: NoopRunTracking = NoopRunTracking()
    tracing: NoopTracing = NoopTracing()
    prompts: NoopPrompts = NoopPrompts()
    models: NoopModelRegistry = NoopModelRegistry()
    evaluation: NoopEvaluationData = NoopEvaluationData()
