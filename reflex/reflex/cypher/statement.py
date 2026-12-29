"""Compiled Cypher statement contract shared by dialect emitters."""

from __future__ import annotations

from collections.abc import Hashable, Mapping
from dataclasses import dataclass
from typing import Any, Literal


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
class EdgeIdentityCheck:
    """Post-check for an edge-upsert guard statement.

    ``start``/``end`` are the serialized node-key identities bound as
    parameters and ``type`` is the relationship type; the batch runner
    compares the returned endpoint/identity row against them so a missing
    endpoint or a rebind to another type/endpoints fails the batch.
    """

    start: str
    end: str
    type: str
    kind: Literal["edge_identity"] = "edge_identity"


# Union of per-kind post-checks attached to incremental statements. New
# check kinds add a frozen dataclass here and a ``match`` arm in
# ``cypher.batch._check_statement``.
type CompiledCheck = EdgeIdentityCheck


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


__all__ = [
    "CompiledCheck",
    "CompiledStatement",
    "EdgeIdentityCheck",
    "SnapshotVerify",
]
