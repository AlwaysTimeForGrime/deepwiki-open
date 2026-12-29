"""Ports for producing and decoding a SCIP index.

Application code depends on these contracts; concrete Pyrefly/protobuf
implementations live under ``adapters/scip``.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path

from ...model.scip.index import ScipIndex


class ScipGenerator(ABC):
    """Generate a SCIP index for a source tree."""

    @abstractmethod
    def generate(self, root: Path) -> ScipIndex:
        """Index ``root`` and return the decoded domain index."""


class ScipDecoder(ABC):
    """Decode a stored SCIP artifact into the domain model."""

    @abstractmethod
    def decode(
        self,
        path: Path,
        *,
        root_rebind: Path | None = None,
        expected_root: Path | None = None,
    ) -> ScipIndex:
        """Decode ``path``.

        Args:
            path: Path to a SCIP artifact.
            root_rebind: Optional checkout root to record as the index's
                ``project_root`` before validation (used for portable pinned
                comparison inputs).
            expected_root: Optional project root the decoded index must
                describe; mismatches are rejected.
        """
