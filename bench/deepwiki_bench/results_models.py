"""Canonical records and path-safe identifiers for published results."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Literal

from pydantic import Field

from .models import BenchModel

SLUG_PATTERN = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
RUN_ID_PATTERN = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{4}Z(?:-r[0-9]+)?$")


class ResultsError(ValueError):
    """Invalid slug, record, duplicate ID, or inconsistent path."""


def validate_slug(value: str, *, field: str) -> str:
    """Validate a lowercase path segment, allowing variant double underscores."""
    val = value.strip()
    if not val or val in (".", "..") or "/" in val or "\\" in val:
        raise ResultsError(
            f"Invalid {field} slug: {value!r}. Must not contain path separators or traversals."
        )
    normalized = val.replace("__", "-")
    if not SLUG_PATTERN.match(normalized):
        raise ResultsError(
            f"Invalid {field} slug: {value!r}. Must be lowercase alphanumeric with hyphens."
        )
    return val


def validate_run_id(value: str) -> str:
    val = value.strip()
    if not RUN_ID_PATTERN.match(val):
        raise ResultsError(
            f"Invalid run_id: {val!r}. Must match YYYY-MM-DDTHHMMZ(-rN)? format."
        )
    return val


class RepoRef(BenchModel):
    name: str
    relative_path: str
    revision: str | None = None
    dirty: bool | None = None
    tree_digest: str | None = None


class InputStats(BenchModel):
    files: int = 0
    bytes: int = 0
    queries: int = 0
    questions_digest: str | None = None


class CodeRef(BenchModel):
    bench_revision: str | None = None
    bench_dirty: bool | None = None
    code_digest: str = ""
    package_version: str = "0.1.0"
    python_version: str = "3.14.9"


class NodeRecord(BenchModel):
    node_id: str
    kind: str
    metrics: dict[str, float] = Field(default_factory=dict)
    usage: dict[str, Any] = Field(default_factory=dict)


class Headline(BenchModel):
    metric: str
    value: float


class ArtifactRecord(BenchModel):
    retention_mode: str = "local_gitignored"
    artifact_uri: str | None = None
    workflow_manifest_sha256: str = ""
    questions_sha256: str | None = None
    decisions_sha256: str | None = None
    chunks_sha256: str | None = None
    ranked_sha256: str | None = None
    inline_decisions: bool = False


class RunRecord(BenchModel):
    schema_version: int = 1
    run_id: str
    created_at: datetime
    repo: RepoRef
    campaign: str
    experiment: str
    variant: str
    recipe: dict[str, Any] = Field(default_factory=dict)
    input: InputStats = Field(default_factory=InputStats)
    code: CodeRef = Field(default_factory=CodeRef)
    nodes: tuple[NodeRecord, ...] = ()
    headline: Headline | None
    usage: dict[str, Any] = Field(default_factory=dict)
    artifacts: ArtifactRecord
    notes: str | None = None


MetaKind = Literal["root", "repo", "campaign", "experiment", "variant"]


class LevelMeta(BenchModel):
    kind: MetaKind
    title: str
    description: str = ""
    question: str | None = None
    success: str | None = None
    hypothesis: str | None = None
    notes: str | None = None
    policy: tuple[str, ...] = ()
