"""Analyzer evidence contracts shared by producers and the binding layer."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from typing import Any, Literal, Mapping

from ..graph.records import NodeKey


def stable_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def stable_digest(value: Any) -> str:
    return hashlib.sha256(stable_json(value).encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class SourceFile:
    path: str
    content: bytes
    sha256: str

    @property
    def byte_count(self) -> int:
        return len(self.content)


@dataclass(frozen=True)
class AnalyzerArtifact:
    schema_version: int
    artifact_id: str
    analyzer: str
    analyzer_version: str
    adapter_mapping_version: str
    environment_fingerprint: str
    config_fingerprint: str
    source_fingerprint: str
    raw_payload: Mapping[str, Any]
    raw_payload_digest: str
    outcome: str
    coverage: Mapping[str, Any]
    diagnostics: Mapping[str, Any] = field(default_factory=dict)
    base_revision: str | None = None
    capabilities: tuple[str, ...] = ()
    elapsed_seconds: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> AnalyzerArtifact:
        data = dict(payload)
        data["capabilities"] = tuple(data.get("capabilities") or ())
        return cls(**data)


@dataclass(frozen=True)
class SourceSpan:
    path: str
    start_byte: int | None
    end_byte: int | None
    start_line: int | None
    start_column: int | None
    end_line: int | None
    end_column: int | None
    coordinate: str = "one-based-line/zero-based-utf8-byte-column"
    precise: bool = True

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any] | None) -> SourceSpan | None:
        return None if payload is None else cls(**dict(payload))


@dataclass(frozen=True)
class EndpointRef:
    id: str
    kind: str
    name: str | None = None
    qualified_path: str | None = None
    span: SourceSpan | None = None
    owner: str | None = None

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        return data


@dataclass(frozen=True)
class EvidenceClaim:
    id: str
    producer: str
    producer_version: str
    relation: str
    endpoints: tuple[str, str]
    granularity: str
    raw_ref: str
    detail: str | None = None
    call_site_span: SourceSpan | None = None
    attributes: Mapping[str, Any] = field(default_factory=dict)

    def semantic_dict(self) -> dict[str, Any]:
        return {
            "producer": self.producer,
            "producer_version": self.producer_version,
            "relation": self.relation,
            "detail": self.detail,
            "endpoints": list(self.endpoints),
            "granularity": self.granularity,
            "raw_ref": self.raw_ref,
            "call_site_span": self.call_site_span.to_dict() if self.call_site_span else None,
            "attributes": dict(self.attributes),
        }


@dataclass(frozen=True)
class EvidenceBatch:
    artifact_identity: str
    source_fingerprint: str
    endpoints: tuple[EndpointRef, ...]
    claims: tuple[EvidenceClaim, ...]
    coverage: Mapping[str, Any]
    diagnostics: Mapping[str, Any]
    base_revision: str | None = None
    measurements: Mapping[str, Any] = field(default_factory=dict)

    def canonical(self) -> tuple[Any, ...]:
        return (
            self.artifact_identity,
            self.source_fingerprint,
            self.base_revision,
            tuple(sorted((item.id, item.kind, item.name, item.qualified_path, item.owner, stable_json(item.span.to_dict() if item.span else None)) for item in self.endpoints)),
            tuple(sorted((item.id, stable_json(item.semantic_dict())) for item in self.claims)),
            stable_json(dict(self.coverage)),
            stable_json(dict(self.diagnostics)),
        )


type EndpointBindingStatus = Literal["matched", "ambiguous", "unresolved"]


@dataclass(frozen=True)
class EndpointBinding:
    status: EndpointBindingStatus
    node_key: NodeKey | None = None
    candidates: tuple[NodeKey, ...] = ()
    reason: str | None = None

    def __post_init__(self) -> None:
        if self.status not in ("matched", "ambiguous", "unresolved"):
            raise ValueError(f"invalid endpoint binding status: {self.status!r}")


@dataclass(frozen=True)
class BoundEvidence:
    batch: EvidenceBatch
    revision: str
    bindings: Mapping[str, EndpointBinding]


__all__ = [
    "AnalyzerArtifact",
    "BoundEvidence",
    "EndpointBinding",
    "EndpointBindingStatus",
    "EndpointRef",
    "EvidenceBatch",
    "EvidenceClaim",
    "SourceFile",
    "SourceSpan",
    "stable_digest",
    "stable_json",
]
