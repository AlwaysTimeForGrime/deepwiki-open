"""MLflow tracing and assessment adapter."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from cerberus_training.adapters.mlflow.client import (
    assessment_source,
    create_client,
    experiment_id,
    mlflow_module,
    wrap_error,
)
from cerberus_training.ports.tracking import TrackingError
from cerberus_training.ports.tracing import (
    AssessmentKind,
    AssessmentRecord,
    AssessmentSourceType,
    SpanRecord,
    TraceRecord,
)


def _span_attributes(
    attributes: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    if not attributes:
        return None
    return {str(key): value for key, value in attributes.items() if value is not None}


class MlflowTracing:
    """MLflow implementation of Guardian's TracingPort."""

    def __init__(
        self,
        *,
        tracking_uri: str | None = None,
    ) -> None:
        self._tracking_uri = tracking_uri

    # pyrefly: ignore[explicit-any]
    def _configure(self, experiment: str) -> Any:
        mlflow = mlflow_module()
        client = create_client(self._tracking_uri)
        exp_id = experiment_id(client, experiment, create=True)
        if exp_id is None:
            raise RuntimeError("Unable to resolve MLflow experiment")
        if self._tracking_uri:
            mlflow.set_tracking_uri(self._tracking_uri)
        mlflow.set_experiment(experiment)
        return mlflow

    # pyrefly: ignore[explicit-any]
    def _log_assessment(
        self,
        mlflow: Any,
        trace_id: str,
        *,
        kind: AssessmentKind,
        name: str,
        value: object,
        rationale: str | None = None,
        source_type: AssessmentSourceType = "CODE",
        source_id: str = "guardian",
        metadata: Mapping[str, object] | None = None,
    ) -> None:
        source = assessment_source(source_type, source_id)
        payload_metadata = dict(metadata) if metadata else None
        if kind == "feedback":
            mlflow.log_feedback(
                trace_id=trace_id,
                name=name,
                value=value,
                rationale=rationale,
                source=source,
                metadata=payload_metadata,
            )
        else:
            mlflow.log_expectation(
                trace_id=trace_id,
                name=name,
                value=value,
                source=source,
                metadata=payload_metadata,
            )

    # pyrefly: ignore[explicit-any]
    def _log_record(
        self,
        mlflow: Any,
        trace_id: str,
        assessment: AssessmentRecord,
    ) -> None:
        self._log_assessment(
            mlflow,
            trace_id,
            kind=assessment.kind,
            name=assessment.name,
            value=assessment.value,
            rationale=assessment.rationale,
            source_type=assessment.source_type,
            source_id=assessment.source_id,
            metadata=assessment.metadata,
        )

    def emit_trace(
        self, *, experiment: str, trace: TraceRecord
    ) -> str | None:
        try:
            mlflow = self._configure(experiment)
            with mlflow.start_span(
                name=trace.name,
                span_type="CHAIN",
                attributes=_span_attributes(dict(trace.attributes)),
            ) as root:
                if trace.inputs is not None:
                    root.set_inputs(trace.inputs)
                for span in trace.spans:
                    with mlflow.start_span(
                        name=span.name,
                        span_type=span.span_type,
                        attributes=_span_attributes(dict(span.attributes)),
                    ) as child:
                        if span.inputs is not None:
                            child.set_inputs(span.inputs)
                        if span.outputs is not None:
                            setter = getattr(child, "set_outputs", None)
                            if callable(setter):
                                setter(span.outputs)
                if trace.outputs is not None:
                    setter = getattr(root, "set_outputs", None)
                    if callable(setter):
                        setter(trace.outputs)
                if trace.tags:
                    mlflow.update_current_trace(tags=dict(trace.tags))
                trace_id = getattr(root, "trace_id", None)
                if trace_id is None:
                    trace_id = mlflow.get_last_active_trace_id()
                if trace_id is None:
                    raise RuntimeError("MLflow did not return a trace id")
                trace_id = str(trace_id)
            if trace.assessments:
                mlflow.flush_trace_async_logging()
            for assessment in trace.assessments:
                self._log_record(mlflow, trace_id, assessment)
            return trace_id
        except TrackingError:
            raise
        except Exception as exc:  # pylint: disable=broad-exception-caught
            raise wrap_error("emit MLflow trace", exc) from exc

    def flush_traces(self) -> None:
        try:
            mlflow = mlflow_module()
            if self._tracking_uri:
                mlflow.set_tracking_uri(self._tracking_uri)
            mlflow.flush_trace_async_logging()
        except Exception as exc:  # pylint: disable=broad-exception-caught
            raise wrap_error("flush MLflow traces", exc) from exc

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
            self._log_assessment(
                mlflow,
                trace_id,
                kind="expectation",
                name=name,
                value=value,
                source_type=source_type,
                source_id=source_id,
                metadata=metadata,
            )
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
            self._log_assessment(
                mlflow,
                trace_id,
                kind="feedback",
                name=name,
                value=value,
                rationale=rationale,
                source_type=source_type,
                source_id=source_id,
                metadata=metadata,
            )
        except Exception as exc:  # pylint: disable=broad-exception-caught
            raise wrap_error("log MLflow feedback", exc) from exc

    # pyrefly: ignore[explicit-any]
    def _configure_current_store(self) -> Any:
        mlflow = mlflow_module()
        if self._tracking_uri:
            mlflow.set_tracking_uri(self._tracking_uri)
        return mlflow


def span_record(
    name: str,
    *,
    span_type: str = "UNKNOWN",
    inputs: object | None = None,
    outputs: object | None = None,
    attributes: dict[str, object] | None = None,
) -> SpanRecord:
    """Convenience factory for callers constructing trace spans."""
    return SpanRecord(
        name=name,
        span_type=span_type,
        inputs=inputs,
        outputs=outputs,
        attributes=attributes or {},
    )
