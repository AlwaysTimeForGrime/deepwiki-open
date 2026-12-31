"""Evaluation dataset/assessment port for Guardian runs."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Protocol

from cerberus_training.ports.tracing import AssessmentSourceType
from cerberus_training.ports.tracking import RunRef


@dataclass(frozen=True)
class DatasetRef:
    """Reference to an evaluation/training dataset without raw rows."""

    name: str
    source: str
    split: str | None = None
    digest: str | None = None
    bytes: int | None = None
    rows: int | None = None


class EvaluationDataPort(Protocol):
    """Guardian-owned evaluation data/expectation/feedback contract."""

    def log_dataset_reference(self, run: RunRef, dataset: DatasetRef) -> None:
        """Record dataset provenance for a run."""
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
        """Attach a trace-level expectation assessment."""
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
        """Attach a trace-level feedback/rationale assessment."""
        ...
