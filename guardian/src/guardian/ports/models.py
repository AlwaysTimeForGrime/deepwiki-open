"""Model registry reference port for Guardian checkpoints and GGUFs."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class ModelVersionRef:
    """Reference to a registered model version without copying weights."""

    name: str
    version: str
    source: str
    run_id: str | None = None
    alias: str | None = None


class ModelRegistryPort(Protocol):
    """Guardian-owned model-version/alias contract."""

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
        """Register an external model-version reference and optional alias."""
        ...
