"""Runtime capture port: isolated trace replay and signature probing."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Protocol


class RuntimeProbe(Protocol):
    """Runtime observations captured for one stamped graph revision."""

    def capture_trace(
        self, root: Path, workload: Sequence[str]
    ) -> tuple[list[dict[str, Any]], int]: ...

    def resolve_signatures(
        self, python: str, qualified_names: Sequence[str]
    ) -> Mapping[str, Mapping[str, Any]]: ...


RuntimeCapture = RuntimeProbe

__all__ = ["RuntimeCapture", "RuntimeProbe"]
