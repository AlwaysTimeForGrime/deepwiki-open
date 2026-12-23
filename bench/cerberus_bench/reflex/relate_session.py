"""Compatibility facade for the legacy Neo4j-shaped Relate connection.

New code should depend on ``ports.cypher`` and composition should construct
``adapters.relate.RelateDriver`` (or another CypherDriver) directly. This
module keeps existing callers working as a thin bridge over those adapters.
"""

from __future__ import annotations

from pathlib import Path

from .adapters.legacy.cypher_compat import CypherCompatDriver
from .adapters.relate.driver import RelateDriver


def connect(path: Path | str) -> CypherCompatDriver:
    """Open ``path`` (.rl or ``:memory:``) through the legacy driver surface."""
    return CypherCompatDriver(RelateDriver.connect(path))


# Backward-compatible name for callers importing the old wrapper class.
RelateDatabase = CypherCompatDriver


__all__ = ["RelateDatabase", "connect"]
