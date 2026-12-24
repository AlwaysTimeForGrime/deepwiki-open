"""Compiled Cypher statement contract shared by dialect emitters."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class CompiledCheck:
    """Post-execution validation declared by an incremental statement.

    ``kind`` selects the validator; ``expected`` carries the compile-time
    values the returned rows must confirm before the batch may advance.
    """

    kind: str
    expected: Mapping[str, Any]


@dataclass(frozen=True)
class CompiledStatement:
    """One parameterized statement produced by a dialect emitter.

    ``verify`` is ``(kind, expected_pairs)`` only for statements whose
    input rows must each resolve to exactly one endpoint pair; the
    executor checks the returned ``ar``/``br`` multiset against it so a
    double match cannot mask a missing one. ``check`` is the incremental
    op-batch validator; ``mutates`` marks whether an engine failure can
    leave an ambiguous write effect.
    """

    query: str
    params: Mapping[str, Any]
    verify: tuple[str, tuple[tuple[Any, Any], ...]] | None = None
    check: CompiledCheck | None = None
    mutates: bool = True


__all__ = ["CompiledCheck", "CompiledStatement"]
