"""Analyzer evidence contracts shared by producers and the binding layer."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from operator import itemgetter
from typing import Literal

from ..graph.records import NodeKey


def stable_json(value: object) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def stable_digest(value: object) -> str:
    return hashlib.sha256(stable_json(value).encode("utf-8")).hexdigest()


def _int_field(value: object) -> int:
    """``int(value)`` restricted to the scalar types ``int()`` accepts."""
    if isinstance(value, (bool, int, float, str, bytes, bytearray)):
        return int(value)
    raise TypeError(
        "int() argument must be a string, a bytes-like object or a real "
        f"number, not '{type(value).__name__}'"
    )


def manifest_fingerprint(entries: Sequence[Mapping[str, object]]) -> str:
    """Fingerprint root-relative source manifest entries portably."""
    rows = sorted(
        (
            (
                str(entry["path"]).replace("\\", "/"),
                entry["sha256"],
                _int_field(entry["bytes"]),
            )
            for entry in entries
        ),
        key=itemgetter(0),
    )
    canonical = [
        {"path": path, "sha256": digest, "bytes": size}
        for path, digest, size in rows
    ]
    return hashlib.sha256(stable_json(canonical).encode("utf-8")).hexdigest()


def _req_str(payload: Mapping[str, object], key: str) -> str:
    value = payload[key]
    if not isinstance(value, str):
        raise ValueError(f"expected string for {key!r}, got {type(value).__name__}")
    return value


def _opt_str(payload: Mapping[str, object], key: str, default: str | None = None) -> str | None:
    value = payload.get(key, default)
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"expected string or None for {key!r}, got {type(value).__name__}")
    return value


def _req_int(payload: Mapping[str, object], key: str) -> int:
    value = payload[key]
    if type(value) is not int:
        raise ValueError(f"expected int for {key!r}, got {type(value).__name__}")
    return value


def _opt_int(payload: Mapping[str, object], key: str) -> int | None:
    value = payload.get(key)
    if value is None:
        return None
    if type(value) is not int:
        raise ValueError(f"expected int or None for {key!r}, got {type(value).__name__}")
    return value


def _opt_float(payload: Mapping[str, object], key: str) -> float | None:
    value = payload.get(key)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"expected float or None for {key!r}, got {type(value).__name__}")
    return float(value)


def _req_mapping(payload: Mapping[str, object], key: str) -> Mapping[str, object]:
    value = payload[key]
    if not isinstance(value, Mapping):
        raise ValueError(f"expected mapping for {key!r}, got {type(value).__name__}")
    return dict(value)


def _opt_mapping(payload: Mapping[str, object], key: str) -> Mapping[str, object]:
    value = payload.get(key)
    if value is None:
        return {}
    if not isinstance(value, Mapping):
        raise ValueError(f"expected mapping or None for {key!r}, got {type(value).__name__}")
    return dict(value)


def _str_tuple(value: object) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
        raise ValueError(f"expected sequence of strings, got {type(value).__name__}")
    out: list[str] = []
    for item in value:
        if not isinstance(item, str):
            raise ValueError(f"expected string capability, got {type(item).__name__}")
        out.append(item)
    return tuple(out)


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
    raw_payload: Mapping[str, object]
    raw_payload_digest: str
    outcome: str
    coverage: Mapping[str, object]
    diagnostics: Mapping[str, object] = field(default_factory=dict)
    base_revision: str | None = None
    capabilities: tuple[str, ...] = ()
    elapsed_seconds: float | None = None

    def to_dict(self) -> dict[str, object]:
        return asdict(self)

    @classmethod
    def from_dict(cls, payload: Mapping[str, object]) -> AnalyzerArtifact:
        return cls(
            schema_version=_req_int(payload, "schema_version"),
            artifact_id=_req_str(payload, "artifact_id"),
            analyzer=_req_str(payload, "analyzer"),
            analyzer_version=_req_str(payload, "analyzer_version"),
            adapter_mapping_version=_req_str(payload, "adapter_mapping_version"),
            environment_fingerprint=_req_str(payload, "environment_fingerprint"),
            config_fingerprint=_req_str(payload, "config_fingerprint"),
            source_fingerprint=_req_str(payload, "source_fingerprint"),
            raw_payload=_req_mapping(payload, "raw_payload"),
            raw_payload_digest=_req_str(payload, "raw_payload_digest"),
            outcome=_req_str(payload, "outcome"),
            coverage=_req_mapping(payload, "coverage"),
            diagnostics=_opt_mapping(payload, "diagnostics"),
            base_revision=_opt_str(payload, "base_revision"),
            capabilities=_str_tuple(payload.get("capabilities")),
            elapsed_seconds=_opt_float(payload, "elapsed_seconds"),
        )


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

    def to_dict(self) -> dict[str, object]:
        return asdict(self)

    @classmethod
    def from_dict(cls, payload: Mapping[str, object] | None) -> SourceSpan | None:
        if payload is None:
            return None
        coordinate = _opt_str(payload, "coordinate", "one-based-line/zero-based-utf8-byte-column")
        precise = payload.get("precise", True)
        if not isinstance(precise, bool):
            raise ValueError(f"expected bool for 'precise', got {type(precise).__name__}")
        return cls(
            path=_req_str(payload, "path"),
            start_byte=_opt_int(payload, "start_byte"),
            end_byte=_opt_int(payload, "end_byte"),
            start_line=_opt_int(payload, "start_line"),
            start_column=_opt_int(payload, "start_column"),
            end_line=_opt_int(payload, "end_line"),
            end_column=_opt_int(payload, "end_column"),
            coordinate=coordinate or "one-based-line/zero-based-utf8-byte-column",
            precise=precise,
        )


@dataclass(frozen=True)
class EndpointRef:
    id: str
    kind: str
    name: str | None = None
    qualified_path: str | None = None
    span: SourceSpan | None = None
    owner: str | None = None

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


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
    attributes: Mapping[str, object] = field(default_factory=dict)

    def semantic_dict(self) -> dict[str, object]:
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
    coverage: Mapping[str, object]
    diagnostics: Mapping[str, object]
    base_revision: str | None = None
    measurements: Mapping[str, object] = field(default_factory=dict)

    def canonical(self) -> tuple[object, ...]:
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
    "manifest_fingerprint",
    "stable_digest",
    "stable_json",
]
