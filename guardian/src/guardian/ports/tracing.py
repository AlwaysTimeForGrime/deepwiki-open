"""Tracing and assessment port for Guardian evaluation observability."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Literal, Protocol

AssessmentKind = Literal["expectation", "feedback"]
AssessmentSourceType = Literal["CODE", "LLM_JUDGE", "HUMAN"]


@dataclass(frozen=True)
class SpanRecord:
    """One child span of an evaluation trace."""

    name: str
    span_type: str = "UNKNOWN"
    inputs: object | None = None
    outputs: object | None = None
    attributes: Mapping[str, object] = field(default_factory=dict)


@dataclass(frozen=True)
class AssessmentRecord:
    """A trace-level expectation or feedback assessment."""

    name: str
    value: object
    rationale: str | None = None
    kind: AssessmentKind = "expectation"
    source_type: AssessmentSourceType = "CODE"
    source_id: str = "guardian"
    metadata: Mapping[str, object] = field(default_factory=dict)


@dataclass(frozen=True)
class TraceRecord:
    """A complete per-row evaluation trace."""

    name: str
    inputs: object | None = None
    outputs: object | None = None
    attributes: Mapping[str, object] = field(default_factory=dict)
    tags: Mapping[str, str] = field(default_factory=dict)
    spans: Sequence[SpanRecord] = ()
    assessments: Sequence[AssessmentRecord] = ()


class TracingPort(Protocol):
    """Guardian-owned tracing contract."""

    def emit_trace(
        self, *, experiment: str, trace: TraceRecord
    ) -> str | None:
        """Emit a trace and return its MLflow trace id."""
        ...

    def flush_traces(self) -> None:
        """Flush async trace logging before process exit/readback."""
        ...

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
        """Attach an expectation assessment to a trace."""
        ...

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
        """Attach feedback/rationale assessment to a trace."""
        ...
