"""Ports and domain value objects for Guardian's experiment tracking platform."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol


class TrackingError(RuntimeError):
    """Typed error raised by tracking adapters when an operation fails."""


@dataclass(frozen=True)
class RunRef:
    """Reference to a tracking run."""

    run_id: str
    experiment_id: str
    experiment: str


class RunTrackingPort(Protocol):
    """Guardian-owned run/params/metrics/tags/artifacts contract."""

    def start_run(
        self,
        *,
        experiment: str,
        run_name: str,
        tags: Mapping[str, str] | None = None,
    ) -> RunRef | None:
        """Create and return a run reference."""
        ...

    def find_run_by_tag(
        self, experiment: str, key: str, value: str
    ) -> RunRef | None:
        """Find the latest run in *experiment* carrying a tag value."""
        ...

    def log_params(
        self, run: RunRef, params: Mapping[str, object]
    ) -> None:
        """Log immutable run parameters."""
        ...

    def log_metrics(
        self, run: RunRef, metrics: Mapping[str, float]
    ) -> None:
        """Log numeric run metrics."""
        ...

    def log_tags(self, run: RunRef, tags: Mapping[str, str]) -> None:
        """Log or update searchable run tags."""
        ...

    def log_artifacts(
        self, run: RunRef, artifacts: Sequence[Path | str]
    ) -> None:
        """Log small local artifact files/directories."""
        ...

    def terminate_run(self, run: RunRef, status: str = "FINISHED") -> None:
        """Set terminal run status."""
        ...
