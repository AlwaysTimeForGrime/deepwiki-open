"""Compiled Cypher statement contract shared by dialect emitters."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class CompiledStatement:
    """One parameterized statement produced by a dialect emitter.

    ``verify`` is ``(kind, expected_pairs)`` only for statements whose
    input rows must each resolve to exactly one endpoint pair; the
    executor checks the returned ``ar``/``br`` multiset against it so a
    double match cannot mask a missing one.
    """

    query: str
    params: Mapping[str, Any]
    verify: tuple[str, tuple[tuple[Any, Any], ...]] | None = None


__all__ = ["CompiledStatement"]
