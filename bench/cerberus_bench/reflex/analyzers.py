"""Shared analyzer-evidence interfaces for optional Reflex evidence producers."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any, Iterable, Mapping, assert_never

from .app.evidence import indexed_python_files, manifest_fingerprint, revision_of
from .app.pipeline.working_graph import GraphView
from .helpers.sources import RelPosixPath
from .model.evidence import (
    AnalyzerArtifact,
    BoundEvidence,
    EndpointBinding,
    EndpointBindingStatus,
    EndpointRef,
    EvidenceBatch,
    EvidenceClaim,
    SourceFile,
    SourceSpan,
    stable_digest,
    stable_json,
)
from .model.graph.changes import Op, UpsertEdge, UpsertNode
from .model.graph.records import NodeKey
from .ports.graph.reader import GraphReader
from .ports.graph.store import UnstampedSnapshotError

_SKIP_DIRS = {".venv", "__pycache__", "_build", "data"}


@dataclass(frozen=True)
class SourceSnapshot:
    project: str
    files: tuple[SourceFile, ...]
    source_fingerprint: str
    language: str = "python"
    include_tests: bool = False
    file_selection_policy: str = "root-relative-python"
    root_diagnostic: str | None = None

    @classmethod
    def from_root(
        cls,
        root: Path,
        *,
        project: str,
        include_tests: bool = False,
        file_selection_policy: str = "root-relative-python",
    ) -> SourceSnapshot:
        root = root.resolve()
        paths = []
        def _path_sort_key(path: Path) -> str:
            return path.relative_to(root).as_posix()

        for path in sorted(root.rglob("*.py"), key=_path_sort_key):
            rel = path.relative_to(root)
            if any(part in _SKIP_DIRS for part in rel.parts):
                continue
            if not include_tests and rel.name.startswith("test_"):
                continue
            paths.append((rel.as_posix(), path))
        return cls._capture_paths(project, paths, include_tests, file_selection_policy, root.as_posix())

    @classmethod
    def from_indexed_view(cls, view: GraphView, *, project: str) -> SourceSnapshot:
        """Capture exactly the Python file set recorded by the base build."""
        paths = []
        seen: set[str] = set()
        for path, relative in indexed_python_files(view):
            if not relative:
                raise ValueError("cannot capture a File node without relative_path")
            rel = PurePosixPath(relative.replace("\\", "/"))
            name = rel.as_posix()
            if rel.is_absolute() or ".." in rel.parts or name in seen:
                raise ValueError(f"invalid or duplicate indexed path: {relative!r}")
            seen.add(name)
            paths.append((name, Path(path)))
        return cls._capture_paths(
            project, paths, any(PurePosixPath(name).name.startswith("test_") for name in seen),
            "indexed-python-files", None,
        )

    @classmethod
    def _capture_paths(
        cls, project: str, paths: Iterable[tuple[str, Path]], include_tests: bool,
        file_selection_policy: str, root_diagnostic: str | None,
    ) -> SourceSnapshot:
        files = []
        def _pair_sort_key(entry: tuple[str, Path]) -> str:
            return entry[0]

        for relative, path in sorted(paths, key=_pair_sort_key):
            payload = path.read_bytes()
            files.append(SourceFile(relative, payload, hashlib.sha256(payload).hexdigest()))
        fingerprint = manifest_fingerprint(
            [
                {"path": item.path, "sha256": item.sha256, "bytes": item.byte_count}
                for item in files
            ]
        )
        return cls(
            project=project,
            files=tuple(files),
            source_fingerprint=fingerprint,
            include_tests=include_tests,
            file_selection_policy=file_selection_policy,
            root_diagnostic=root_diagnostic,
        )

    @property
    def manifest(self) -> tuple[dict[str, Any], ...]:
        return tuple(
            {"path": item.path, "sha256": item.sha256, "bytes": item.byte_count}
            for item in self.files
        )

    def content_for(self, path: str) -> bytes | None:
        normalized = path.replace("\\", "/")
        for item in self.files:
            if item.path == normalized:
                return item.content
        return None


@dataclass(frozen=True)
class AnalyzerRequest:
    snapshot: SourceSnapshot
    capabilities: tuple[str, ...]
    producer_config: Mapping[str, Any] = field(default_factory=dict)
    execution_budget_seconds: float | None = None


def _matched_endpoint_key(binding: EndpointBinding) -> NodeKey | None:
    """Return the bound key when matched; ambiguous and unresolved carry none."""
    status = binding.status
    match status:
        case "matched":
            return binding.node_key
        case "ambiguous":
            return None
        case "unresolved":
            return None
        case _:
            assert_never(status)


def _path_matches(props: Mapping[str, Any], relative_path: RelPosixPath) -> bool:
    rel = props.get("relative_path")
    if rel == relative_path:
        return True
    path = str(props.get("path", "")).replace("\\", "/")
    return path.endswith("/" + relative_path)


def _compatible_label(kind: str) -> str | None:
    return {"function": "Function", "class": "Class"}.get(kind)


def _bind_endpoint(view: GraphReader, endpoint: EndpointRef) -> EndpointBinding:
    label = _compatible_label(endpoint.kind)
    if label is None or endpoint.name is None:
        return EndpointBinding("unresolved", reason="no canonical declaration kind")
    relative_path = RelPosixPath(endpoint.span.path) if endpoint.span is not None else None
    nodes = []
    for key, node in view.nodes().items():
        if label not in node.labels or node.props.get("name") != endpoint.name:
            continue
        if relative_path is not None and not _path_matches(node.props, relative_path):
            continue
        nodes.append((key, node))
    if endpoint.span is not None and endpoint.span.start_line is not None:
        exact = [
            key for key, node in nodes if node.props.get("line_number") == endpoint.span.start_line
        ]
        if len(exact) == 1:
            return EndpointBinding("matched", node_key=exact[0])
        if len(exact) > 1:
            return EndpointBinding("ambiguous", candidates=tuple(sorted(exact)), reason="multiple exact declarations")
    keys = tuple(sorted(key for key, _node in nodes))
    if len(keys) == 1:
        if endpoint.span is None or endpoint.span.start_line is None:
            return EndpointBinding("matched", node_key=keys[0])
        node = view.nodes()[keys[0]]
        line = int(node.props.get("line_number") or 0)
        end = int(node.props.get("end_line") or line)
        if line <= endpoint.span.start_line <= max(end, line):
            return EndpointBinding("matched", node_key=keys[0])
    if len(keys) > 1:
        return EndpointBinding("ambiguous", candidates=keys, reason="duplicate scoped names")
    return EndpointBinding("unresolved", reason="no compatible canonical declaration")


def bind_evidence(
    view: GraphReader,
    revision: str,
    source: SourceSnapshot,
    batch: EvidenceBatch,
) -> BoundEvidence:
    base_revision = view.base_revision()
    if base_revision is None:
        raise UnstampedSnapshotError(
            "cannot bind evidence to an unstamped graph snapshot: "
            "base revision is required"
        )
    _revision_key, revision_node = revision_of(view)
    actual = str(revision_node.props["revision"])
    if actual != revision:
        raise ValueError(f"evidence revision {revision!r} does not match base revision {actual!r}")
    if revision_node.props.get("source_fingerprint") != source.source_fingerprint:
        raise ValueError("source fingerprint mismatch between evidence artifact and base revision")
    if batch.source_fingerprint != source.source_fingerprint:
        raise ValueError("artifact source fingerprint does not match the binding source manifest")
    if batch.base_revision is not None and batch.base_revision != revision:
        raise ValueError("artifact base revision does not match the binding revision")
    return BoundEvidence(
        batch=batch,
        revision=revision,
        bindings={endpoint.id: _bind_endpoint(view, endpoint) for endpoint in batch.endpoints},
    )


def materialized_claim_id(claim: EvidenceClaim, revision: str) -> str:
    digest = stable_digest({"revision": revision, "claim": claim.semantic_dict()})[:32]
    return f"{claim.producer}:{claim.relation.lower()}:{digest}"


def _endpoint_payload(endpoint: EndpointRef, binding: EndpointBinding) -> dict[str, Any]:
    return {
        "id": endpoint.id,
        "kind": endpoint.kind,
        "name": endpoint.name,
        "qualified_path": endpoint.qualified_path,
        "owner": endpoint.owner,
        "span": endpoint.span.to_dict() if endpoint.span else None,
        "binding": {
            "status": binding.status,
            "node_key": list(binding.node_key) if binding.node_key is not None else None,
            "candidates": [list(key) for key in binding.candidates],
            "reason": binding.reason,
        },
    }


def apply_evidence(view: GraphView, revision: str, bound: BoundEvidence) -> GraphView:
    """Apply a bound analyzer batch, revalidating it against this reader.

    A ``BoundEvidence`` produced against one view must not be applied to a
    different or mutated graph: the base revision, the recorded source
    fingerprint, and every matched endpoint binding are rechecked before
    any op is emitted.
    """
    base = view.base_revision()
    if base is None:
        raise UnstampedSnapshotError(
            "cannot apply evidence to an unstamped graph snapshot: "
            "base revision is required"
        )
    _revision_key, revision_node = revision_of(view)
    if (
        str(revision_node.props["revision"]) != revision
        or bound.revision != revision
        or base.revision != revision
    ):
        raise ValueError("evidence application revision does not match the graph revision")
    if bound.batch.source_fingerprint != revision_node.props.get("source_fingerprint"):
        raise ValueError(
            "bound evidence source fingerprint does not match the graph revision"
        )
    nodes = view.nodes()
    endpoints = {endpoint.id: endpoint for endpoint in bound.batch.endpoints}
    for endpoint_id, binding in bound.bindings.items():
        node_key = _matched_endpoint_key(binding)
        if node_key is None:
            continue
        node = nodes.get(node_key)
        endpoint = endpoints.get(endpoint_id)
        label = _compatible_label(endpoint.kind) if endpoint is not None else None
        if node is None or (label is not None and label not in node.labels):
            raise ValueError(
                f"bound endpoint {endpoint_id!r} no longer resolves in this graph"
            )
    ops: list[Op] = []
    for claim in bound.batch.claims:
        identifier = materialized_claim_id(claim, revision)
        roles = ("subject", "object")
        endpoint_payloads = {}
        for role, endpoint_id in zip(roles, claim.endpoints, strict=True):
            endpoint = endpoints[endpoint_id]
            endpoint_payloads[role] = _endpoint_payload(endpoint, bound.bindings[endpoint_id])
        payload = {
            "claim_id": claim.id,
            "producer": claim.producer,
            "producer_version": claim.producer_version,
            "relation": claim.relation,
            "detail": claim.detail,
            "granularity": claim.granularity,
            "raw_ref": claim.raw_ref,
            "artifact": bound.batch.artifact_identity,
            "call_site_span": claim.call_site_span.to_dict() if claim.call_site_span else None,
            "endpoints": endpoint_payloads,
            "attributes": dict(claim.attributes),
            "diagnostics": dict(bound.batch.diagnostics),
        }
        key = ("ReflexEvidence", identifier)
        ops.append(
            UpsertNode(
                key,
                frozenset({"ReflexEvidence"}),
                {
                    "id": identifier,
                    "kind": "analyzer-claim",
                    "revision": revision,
                    "producer": claim.producer,
                    "producer_version": claim.producer_version,
                    "relation": claim.relation,
                    "granularity": claim.granularity,
                    "payload": stable_json(payload),
                },
            )
        )
        owner_edges: set[tuple[NodeKey, str]] = set()
        for role, endpoint_id in zip(roles, claim.endpoints, strict=True):
            binding = bound.bindings[endpoint_id]
            matched_key = _matched_endpoint_key(binding)
            if matched_key is not None:
                ops.append(
                    UpsertEdge(
                        ("EVIDENCE_ENDPOINT", key, matched_key, role),
                        "EVIDENCE_ENDPOINT",
                        key,
                        matched_key,
                        {
                            "role": role,
                            "claim_id": claim.id,
                            "evidence_id": identifier,
                            "producer": claim.producer,
                            "relation": claim.relation,
                        },
                    )
                )
            owner_id = endpoints[endpoint_id].owner
            if owner_id is None:
                continue
            owner_key = _matched_endpoint_key(bound.bindings[owner_id])
            if owner_key is not None:
                owner_edges.add((owner_key, owner_id))
        for owner_key, owner_id in sorted(owner_edges):
            ops.append(
                UpsertEdge(
                    ("EVIDENCE_ENDPOINT", key, owner_key, "owner"),
                    "EVIDENCE_ENDPOINT",
                    key,
                    owner_key,
                    {
                        "role": "owner",
                        "owner_endpoint": owner_id,
                        "claim_id": claim.id,
                        "evidence_id": identifier,
                        "producer": claim.producer,
                        "relation": claim.relation,
                    },
                )
            )
    return view.apply(*ops)


__all__ = [
    "AnalyzerArtifact",
    "AnalyzerRequest",
    "BoundEvidence",
    "EndpointBinding",
    "EndpointRef",
    "EvidenceBatch",
    "EvidenceClaim",
    "SourceFile",
    "SourceSnapshot",
    "SourceSpan",
    "apply_evidence",
    "bind_evidence",
    "materialized_claim_id",
    "stable_digest",
    "stable_json",
]
