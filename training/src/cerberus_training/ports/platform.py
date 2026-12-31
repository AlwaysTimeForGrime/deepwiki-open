"""Composite tracking platform protocol used by the application facade."""

from __future__ import annotations

from typing import Protocol

from cerberus_training.ports.evaluation import EvaluationDataPort
from cerberus_training.ports.models import ModelRegistryPort
from cerberus_training.ports.prompts import PromptPort
from cerberus_training.ports.tracing import TracingPort
from cerberus_training.ports.tracking import RunTrackingPort


class TrackingPlatform(Protocol):
    """Bundle of Guardian-owned tracking ports."""

    runs: RunTrackingPort
    tracing: TracingPort
    prompts: PromptPort
    models: ModelRegistryPort
    evaluation: EvaluationDataPort
