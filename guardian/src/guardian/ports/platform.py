"""Composite tracking platform protocol used by the application facade."""

from __future__ import annotations

from typing import Protocol

from guardian.ports.evaluation import EvaluationDataPort
from guardian.ports.models import ModelRegistryPort
from guardian.ports.prompts import PromptPort
from guardian.ports.tracing import TracingPort
from guardian.ports.tracking import RunTrackingPort


class TrackingPlatform(Protocol):
    """Bundle of Guardian-owned tracking ports."""

    runs: RunTrackingPort
    tracing: TracingPort
    prompts: PromptPort
    models: ModelRegistryPort
    evaluation: EvaluationDataPort
