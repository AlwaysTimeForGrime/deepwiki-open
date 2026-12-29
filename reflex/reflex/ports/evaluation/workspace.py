"""Evaluation port contracts for invocation-local workspaces."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, Protocol

from ...model.graph.revision import GraphRecordsSource
from ...model.graph.snapshot import GraphSnapshot

type EngineName = Literal["relate", "ocg"]
type ProbeOperation = Literal["read", "write"]
type AccessMode = Literal["read", "write"]
type QueryStatus = Literal["pass", "error"]


class UnsupportedEngineError(ValueError):
    """Raised when a requested workspace engine has no adapter."""


class WorkspaceSeedError(RuntimeError):
    """Raised when a workspace cannot preserve the supplied graph view."""


def normalize_engine(engine: object) -> EngineName:
    """Validate and normalize a workspace engine name before dispatch."""
    if not isinstance(engine, str):
        raise UnsupportedEngineError(f"unsupported workspace engine {engine!r}")
    normalized = engine.lower()
    if normalized == "relate":
        return "relate"
    if normalized == "ocg":
        return "ocg"
    raise UnsupportedEngineError(f"unsupported workspace engine {engine!r}")


def normalize_probe_operation(operation: object) -> ProbeOperation:
    """Validate a child memory-probe operation before opening a workspace."""
    if operation == "read":
        return "read"
    if operation == "write":
        return "write"
    raise ValueError(f"unknown memory probe operation {operation!r}")


def validate_access(access: object) -> AccessMode:
    """Validate a workspace query access mode."""
    if access == "read":
        return "read"
    if access == "write":
        return "write"
    raise ValueError("workspace access must be 'read' or 'write'")


@dataclass(frozen=True)
class WorkspaceDiagnostic:
    """A typed, reportable workspace failure."""

    engine: str
    phase: str
    message: str
    query_name: str | None = None


@dataclass(frozen=True)
class QueryOutcome:
    """Rows or a diagnostic from one authored query execution."""

    rows: tuple[dict[str, object], ...] = ()
    diagnostic: WorkspaceDiagnostic | None = None
    elapsed_seconds: float = 0.0

    @property
    def status(self) -> QueryStatus:
        return "error" if self.diagnostic is not None else "pass"


@dataclass(frozen=True)
class ReadQueryFamily:
    """One actual Reflex read family and its typed parameters."""

    name: str
    query: str
    params: Mapping[str, object] = field(default_factory=dict)
    unordered_columns: frozenset[str] = frozenset()


class Workspace(Protocol):
    """Engine-agnostic invocation-local workspace port."""

    engine: str

    def seed(self, graph: GraphRecordsSource) -> None: ...

    def execute(
        self,
        query: str,
        params: Mapping[str, object] | None = None,
        *,
        access: str = "read",
    ) -> QueryOutcome: ...

    def snapshot(self) -> GraphSnapshot: ...

    def close(self) -> None: ...


class WorkspaceFactory(Protocol):
    """Factory port selecting an engine-specific workspace."""

    def open(
        self, engine: str, config: Mapping[str, object] | None = None
    ) -> Workspace: ...


class SnapshotArchiver(Protocol):
    """Port for staging and re-reading an evaluation `.rl` snapshot."""

    def publish_and_read(
        self, snapshot: GraphSnapshot, target: Path
    ) -> GraphSnapshot: ...


__all__ = [
    "AccessMode",
    "EngineName",
    "ProbeOperation",
    "QueryOutcome",
    "QueryStatus",
    "ReadQueryFamily",
    "SnapshotArchiver",
    "UnsupportedEngineError",
    "Workspace",
    "WorkspaceDiagnostic",
    "WorkspaceFactory",
    "WorkspaceSeedError",
    "normalize_engine",
    "normalize_probe_operation",
    "validate_access",
]
