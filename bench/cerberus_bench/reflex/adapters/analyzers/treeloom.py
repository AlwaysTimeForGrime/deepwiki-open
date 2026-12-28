"""Treeloom analyzer adapter: capture once, normalize replayable evidence."""

from __future__ import annotations

import json
import sys
import time
from collections.abc import Mapping, Sequence
from importlib.metadata import PackageNotFoundError, version as package_version
from pathlib import Path

from ...model.evidence.contracts import (
    AnalyzerArtifact,
    EndpointRef,
    EvidenceBatch,
    EvidenceClaim,
    SourceSpan,
    stable_digest,
)
from ...ports.analyzers.analyzer import AnalyzerRequest, SourceSnapshot

_MAPPING_VERSION = "treeloom-python-v1"
_SUPPORTED_SUFFIXES = {".py", ".pyi"}
_PROJECTIONS = {
    "calls": ("CALL_CANDIDATE", "call-site", "call-candidates"),
    "flows_to": ("CONTROL_FLOW", "statement", "control-flow"),
    "branches_to": ("CONTROL_FLOW", "statement", "control-flow"),
    "defined_by": ("DEF_USE", "statement", "def-use"),
    "used_by": ("DEF_USE", "statement", "def-use"),
    "data_flows_to": ("DEF_USE", "statement", "def-use"),
}
_STRUCTURAL_KINDS = {"contains", "has_parameter"}


def _version(package: str) -> str:
    try:
        return package_version(package)
    except PackageNotFoundError:
        return "uninstalled"


def _namespace(node_id: str) -> str:
    return "treeloom:" + node_id


def _path(value: object) -> str:
    return str(value or "").replace("\\", "/")


def _as_mapping(value: object) -> Mapping[str, object]:
    if isinstance(value, Mapping):
        return value
    return {}


def _as_list(value: object) -> list[object]:
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        return list(value)
    return []


def _as_opt_int(value: object) -> int | None:
    return value if type(value) is int else None


class TreeloomAdapter:
    """Own the Treeloom-specific API behind the shared analyzer contract."""

    analyzer = "treeloom"

    def capture(self, request: AnalyzerRequest) -> AnalyzerArtifact:
        from treeloom import CPGBuilder, to_json

        started = time.perf_counter()
        files = sorted(item.path for item in request.snapshot.files)
        skipped = sorted(path for path in files if Path(path).suffix not in _SUPPORTED_SUFFIXES)
        attempted = sorted(path for path in files if path not in skipped)
        diagnostics: dict[str, object] = {}
        builder = CPGBuilder(timeout=request.execution_budget_seconds)
        for item in request.snapshot.files:
            if item.path in attempted:
                builder.add_source(item.content, item.path, "python")
        raw: dict[str, object]
        try:
            graph = builder.build()
            loaded = json.loads(to_json(graph))
            raw = dict(loaded) if isinstance(loaded, Mapping) else {}
        except Exception as exc:  # capture failure must remain portable evidence
            raw = {
                "treeloom_version": _version("treeloom"),
                "nodes": [],
                "edges": [],
                "annotations": {},
                "edge_annotations": {},
            }
            diagnostics["capture_error"] = f"{type(exc).__name__}: {exc}"

        analyzed = sorted(
            {
                _path(_as_mapping(_as_mapping(node).get("location")).get("file"))
                for node in _as_list(raw.get("nodes"))
                if _as_mapping(_as_mapping(node).get("location")).get("file")
            }
        )
        failed = sorted(path for path in attempted if path not in analyzed)
        if diagnostics.get("capture_error"):
            outcome = "failed"
        elif failed and analyzed:
            outcome = "partial"
        elif failed and attempted:
            outcome = "failed"
        else:
            outcome = "success"
        coverage: dict[str, object] = {
            "attempted": attempted,
            "analyzed": analyzed,
            "skipped": skipped,
            "failed": failed,
        }
        raw_digest = stable_digest(raw)
        environment = {
            "python": sys.version.split()[0],
            "treeloom": _version("treeloom"),
            "tree-sitter": _version("tree-sitter"),
            "tree-sitter-python": _version("tree-sitter-python"),
        }
        config: dict[str, object] = {
            "capabilities": sorted(request.capabilities),
            "producer_config": dict(request.producer_config),
            "execution_budget_seconds": request.execution_budget_seconds,
        }
        artifact_id = "treeloom:" + stable_digest(
            {
                "source": request.snapshot.source_fingerprint,
                "raw": raw_digest,
                "mapping": _MAPPING_VERSION,
            }
        )[:32]
        return AnalyzerArtifact(
            schema_version=1,
            artifact_id=artifact_id,
            analyzer=self.analyzer,
            analyzer_version=environment["treeloom"],
            adapter_mapping_version=_MAPPING_VERSION,
            environment_fingerprint=stable_digest(environment),
            config_fingerprint=stable_digest(config),
            source_fingerprint=request.snapshot.source_fingerprint,
            raw_payload=raw,
            raw_payload_digest=raw_digest,
            outcome=outcome,
            coverage=coverage,
            diagnostics=diagnostics,
            capabilities=tuple(sorted(request.capabilities)),
            elapsed_seconds=time.perf_counter() - started,
        )

    @staticmethod
    def _line_offsets(content: bytes) -> list[int]:
        offsets = [0]
        for index, byte in enumerate(content):
            if byte == 10:
                offsets.append(index + 1)
        return offsets

    @classmethod
    def _absolute_byte(cls, content: bytes, line: int | None, column: int | None) -> int | None:
        if line is None or column is None or line < 1:
            return None
        offsets = cls._line_offsets(content)
        if line > len(offsets):
            return None
        return offsets[line - 1] + column

    @classmethod
    def _span(cls, node: Mapping[str, object], snapshot: SourceSnapshot) -> SourceSpan | None:
        location = _as_mapping(node.get("location"))
        path = _path(location.get("file"))
        if not path:
            return None
        content = snapshot.content_for(path)
        end = _as_mapping(node.get("end_location"))
        start_line = _as_opt_int(location.get("line"))
        start_col = _as_opt_int(location.get("column"))
        end_line = _as_opt_int(end.get("line"))
        end_col = _as_opt_int(end.get("column"))
        start_byte = end_byte = None
        if content is not None:
            start_byte = cls._absolute_byte(content, start_line, start_col)
            end_byte = cls._absolute_byte(content, end_line, end_col)
        precise = bool(end) and end_byte is not None
        return SourceSpan(
            path=path,
            start_byte=start_byte,
            end_byte=end_byte,
            start_line=start_line,
            start_column=start_col,
            end_line=end_line,
            end_column=end_col,
            precise=precise,
        )

    @staticmethod
    def _owner(node: Mapping[str, object], nodes: Mapping[str, Mapping[str, object]]) -> str | None:
        scope = node.get("scope")
        seen: set[str] = set()
        while isinstance(scope, str) and scope and scope not in seen:
            seen.add(scope)
            parent = nodes.get(scope)
            if parent is None:
                return None
            if parent.get("kind") in {"function", "class"}:
                return _namespace(scope)
            scope = parent.get("scope")
        return None

    def normalize(self, artifact: AnalyzerArtifact, snapshot: SourceSnapshot) -> EvidenceBatch:
        """Project a captured artifact without invoking Treeloom."""
        started = time.perf_counter()
        if artifact.analyzer != self.analyzer:
            raise ValueError(f"cannot normalize {artifact.analyzer!r} with the Treeloom adapter")
        if artifact.source_fingerprint != snapshot.source_fingerprint:
            raise ValueError("artifact source fingerprint does not match the supplied manifest")
        raw_nodes = [_as_mapping(item) for item in _as_list(artifact.raw_payload.get("nodes"))]
        raw_edges = [_as_mapping(item) for item in _as_list(artifact.raw_payload.get("edges"))]
        nodes = {str(node["id"]): node for node in raw_nodes if node.get("id")}

        endpoints: list[EndpointRef] = []
        missing_positions = 0
        for raw_id, node in nodes.items():
            span = self._span(node, snapshot)
            if span is None or span.start_byte is None or span.end_byte is None:
                missing_positions += 1
            path = span.path if span else _path(_as_mapping(node.get("location")).get("file"))
            name = node.get("name")
            endpoints.append(
                EndpointRef(
                    id=_namespace(raw_id),
                    kind=str(node.get("kind")),
                    name=str(name) if name is not None else None,
                    qualified_path=f"{path}:{name}" if path and name else None,
                    span=span,
                    owner=self._owner(node, nodes),
                )
            )
        endpoints_by_id = {endpoint.id: endpoint for endpoint in endpoints}

        requested = set(artifact.capabilities or ("call-candidates", "control-flow", "def-use"))
        claims: list[EvidenceClaim] = []
        unprojected: dict[str, int] = {}
        interprocedural_skipped = 0
        incomplete_edges = 0
        for edge in raw_edges:
            kind = str(edge.get("kind"))
            projection = _PROJECTIONS.get(kind)
            if projection is None or projection[2] not in requested:
                if kind not in _STRUCTURAL_KINDS:
                    unprojected[kind] = unprojected.get(kind, 0) + 1
                continue
            attrs = _as_mapping(edge.get("attrs"))
            if kind == "data_flows_to" and attrs.get("interprocedural"):
                interprocedural_skipped += 1
                continue
            source = str(edge.get("source"))
            target = str(edge.get("target"))
            subject = endpoints_by_id.get(_namespace(source))
            obj = endpoints_by_id.get(_namespace(target))
            if subject is None or obj is None:
                incomplete_edges += 1
                continue
            relation, granularity, _capability = projection
            raw_ref = "edge:" + stable_digest(
                {
                    "source": source,
                    "target": target,
                    "kind": kind,
                    "attrs": dict(attrs),
                }
            )[:24]
            call_span = subject.span if relation == "CALL_CANDIDATE" else None
            semantic = {
                "producer": self.analyzer,
                "producer_version": artifact.analyzer_version,
                "relation": relation,
                "detail": kind,
                "subject": subject.id,
                "object": obj.id,
                "granularity": granularity,
                "raw_ref": raw_ref,
                "call_site_span": call_span.to_dict() if call_span else None,
                "attrs": dict(attrs),
            }
            claim_id = f"treeloom:{relation.lower()}:{stable_digest(semantic)[:24]}"
            claims.append(
                EvidenceClaim(
                    id=claim_id,
                    producer=self.analyzer,
                    producer_version=artifact.analyzer_version,
                    relation=relation,
                    endpoints=(subject.id, obj.id),
                    granularity=granularity,
                    raw_ref=raw_ref,
                    detail=kind,
                    call_site_span=call_span,
                    attributes=dict(attrs),
                )
            )

        diagnostics: dict[str, object] = dict(artifact.diagnostics)
        diagnostics.update(
            {
                "missing_positions": missing_positions,
                "unprojected_edge_kinds": dict(sorted(unprojected.items())),
                "interprocedural_edges_skipped": interprocedural_skipped,
                "incomplete_edges": incomplete_edges,
                "raw_node_count": len(raw_nodes),
                "raw_edge_count": len(raw_edges),
            }
        )
        relation_counts: dict[str, int] = {}
        granularity_counts: dict[str, int] = {}
        for item in claims:
            relation_counts[item.relation] = relation_counts.get(item.relation, 0) + 1
            granularity_counts[item.granularity] = granularity_counts.get(item.granularity, 0) + 1
        measurements: dict[str, object] = {
            "projection_seconds": time.perf_counter() - started,
            "added_facts": {
                "total": len(claims),
                "by_relation": dict(sorted(relation_counts.items())),
                "by_granularity": dict(sorted(granularity_counts.items())),
            },
        }
        return EvidenceBatch(
            artifact_identity=artifact.artifact_id,
            source_fingerprint=artifact.source_fingerprint,
            endpoints=tuple(sorted(endpoints, key=lambda endpoint: endpoint.id)),
            claims=tuple(sorted(claims, key=lambda claim: claim.id)),
            coverage=dict(artifact.coverage),
            diagnostics=diagnostics,
            base_revision=artifact.base_revision,
            measurements=measurements,
        )


__all__ = ["TreeloomAdapter"]
