"""Shared result type for submitted SageMaker training backends."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class SubmittedJob:
    """Returned handles from a backend submission."""

    job_name: str
    # pyrefly: ignore[explicit-any]
    trainer: Any
    # pyrefly: ignore[explicit-any]
    training_job: Any | None = None
    dry_run: bool = False
