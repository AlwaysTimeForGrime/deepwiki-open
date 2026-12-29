"""Application-layer analyzer source capture, binding, and evidence materialization."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import assert_never

from ...helpers.sources import RelPosixPath
from ...model.evidence.contracts import (
    BoundEvidence,
    EndpointBinding,
    EndpointRef,
    EvidenceBatch,
    EvidenceClaim,
    stable_digest,
    stable_json,
)
from ...model.graph.changes import Op, UpsertEdge, UpsertNode
from ...model.graph.records import NodeKey, prop_int
from ...ports.analyzers.analyzer import SourceSnapshot
from ...ports.graph.reader import GraphReader
from ...ports.graph.store import UnstampedSnapshotError
from ..pipeline.working_graph import GraphView
from .binding import revision_of
from .capture import indexed_python_files


def indexed_source_snapshot(view: GraphReader, *, project: str) -> SourceSnapshot:
    """Capture exactly the Python file set recorded by the base build."""
    paths: list[tuple[str, Path]] = []
    for path, relative in indexed_python_files(view):
        if not relative:
            raise ValueError("cannot capture a File node without relative_path")
        paths.append((relative, Path(path)))
    return SourceSnapshot.from_paths(
        project,
        paths,
        include_tests=None,
        file_selection_policy="indexed-python-files",
        root_diagnostic=None,
    )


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


def path_matches(props: Mapping[str, object], relative_path: RelPosixPath) -> bool:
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
        if relative_path is not None and not path_matches(node.props, relative_path):
            continue
        nodes.append((key, node))
    if endpoint.span is not None and endpoint.span.start_line is not None:
        exact = [
            key for key, node in nodes if node.props.get("line_number") == endpoint.span.start_line
        ]
        if len(exact) == 1:
            return EndpointBinding("matched", node_key=exact[0])
        if len(exact) > 1:
            return EndpointBinding(
                "ambiguous",
                candidates=tuple(sorted(exact)),
                reason="multiple exact declarations",
            )
    keys = tuple(sorted(key for key, _node in nodes))
    if len(keys) == 1:
        if endpoint.span is None or endpoint.span.start_line is None:
            return EndpointBinding("matched", node_key=keys[0])
        node = view.nodes()[keys[0]]
        line = prop_int(node, "line_number")
        end = prop_int(node, "end_line", line)
        if line <= endpoint.span.start_line <= max(end, line):
            return EndpointBinding("matched", node_key=keys[0])
    if len(keys) > 1:
        return EndpointBinding("ambiguous", candidates=keys, reason="duplicate scoped names")
    return EndpointBinding("unresolved", reason="no compatible canonical declaration")


def bind_analyzer_evidence(
    view: GraphReader,
    revision: str,
    source: SourceSnapshot,
    batch: EvidenceBatch,
) -> BoundEvidence:
    """Bind static-analyzer claims against a stamped ``GraphReader``."""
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


def _endpoint_payload(endpoint: EndpointRef, binding: EndpointBinding) -> dict[str, object]:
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


def apply_analyzer_evidence(
    view: GraphView, revision: str, bound: BoundEvidence
) -> GraphView:
    """Apply a bound analyzer batch, revalidating it against ``view``."""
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
        endpoint_payloads: dict[str, dict[str, object]] = {}
        for role, endpoint_id in zip(roles, claim.endpoints, strict=True):
            endpoint = endpoints[endpoint_id]
            endpoint_payloads[role] = _endpoint_payload(endpoint, bound.bindings[endpoint_id])
        payload: dict[str, object] = {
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
        key: NodeKey = ("ReflexEvidence", identifier)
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
    "apply_analyzer_evidence",
    "bind_analyzer_evidence",
    "indexed_source_snapshot",
    "materialized_claim_id",
    "path_matches",
]
