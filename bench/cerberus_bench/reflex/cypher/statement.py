"""Compiled Cypher statement contract shared by dialect emitters."""

from __future__ import annotations

from collections.abc import Hashable, Mapping
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class SnapshotVerify:
    """Expected endpoint resolution for one snapshot edge batch.

    ``kind`` is the relationship type, used in the failure message.
    ``expected_pairs`` holds one ``(a_ref, b_ref)`` token pair per input
    row; the tokens only need to be hashable so the executor can compare
    the returned ``ar``/``br`` multiset against them.
    """

    kind: str
    expected_pairs: tuple[tuple[Hashable, Hashable], ...]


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

    ``verify`` is set only for statements whose input rows must each
    resolve to exactly one endpoint pair; the executor checks the
    returned ``ar``/``br`` multiset against it so a double match cannot
    mask a missing one. ``check`` is the incremental op-batch validator;
    ``mutates`` marks whether an engine failure can leave an ambiguous
    write effect.
    """

    query: str
    params: Mapping[str, Any]
    verify: SnapshotVerify | None = None
    check: CompiledCheck | None = None
    mutates: bool = True


__all__ = ["CompiledCheck", "CompiledStatement", "SnapshotVerify"]
