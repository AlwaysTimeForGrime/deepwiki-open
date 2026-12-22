"""Deterministic comparison inputs and engine-independent result equality.

The analyzer/workspace evaluations compare semantics rather than storage:
engine element IDs are discarded, row order is canonicalized without dropping
duplicate rows, and graph coverage is reported independently of publication.
"""

from __future__ import annotations

import hashlib
import json
import time
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Mapping

from . import scip_pb2
from .lsp_script import ScriptedLsp
from .pipeline import rebuild, stamp_revision
from .publish import normalize_view, publish_view
from .view import GraphView

_SKIP_DIRS = {".venv", "__pycache__", "_build", "data"}
_ENGINE_ID_KEYS = {"engine_id", "element_id", "elementid"}


@dataclass(frozen=True)
class ComparisonInputs:
    """The pinned inputs for one graph/workspace comparison."""

    root: Path
    manifest: tuple[dict[str, Any], ...]
    scip: Path
    lsp_script: Path
    base: Path


def source_manifest(root: Path) -> tuple[dict[str, Any], ...]:
    """Root-relative Python file manifest with content digests.

    Absolute roots deliberately do not appear in the manifest, so the same
    selected files hash identically when a fixture is copied to another root.
    """
    root = root.resolve()
    rows = []
    for path in sorted(root.rglob("*.py"), key=lambda p: p.relative_to(root).as_posix()):
        rel = path.relative_to(root)
        if any(part in _SKIP_DIRS for part in rel.parts):
            continue
        payload = path.read_bytes()
        rows.append(
            {
                "path": rel.as_posix(),
                "bytes": len(payload),
                "sha256": hashlib.sha256(payload).hexdigest(),
            }
        )
    return tuple(rows)


def pinned_comparison_inputs(workload: Path, root: Path, temporary: Path) -> ComparisonInputs:
    """Materialize checkout-specific copies of saved comparison inputs.

    The committed SCIP payload is portable: its document occurrences, symbols,
    and ordering are pinned, while only the inherently machine-specific
    ``project_root`` URI is rebound to the checkout being evaluated.
    """
    root = root.resolve()
    temporary.mkdir(parents=True, exist_ok=True)
    index = scip_pb2.Index()  # pyrefly: ignore[missing-attribute]
    index.ParseFromString((workload / "index.scip").read_bytes())
    index.metadata.project_root = root.as_uri()
    scip = temporary / "index.scip"
    scip.write_bytes(index.SerializeToString())
    lsp = temporary / "lsp.json"
    lsp.write_bytes((workload / "lsp.json").read_bytes())
    manifest = tuple(
        json.loads((workload / "manifest.json").read_text(encoding="utf-8"))
    )
    return ComparisonInputs(
        root=root,
        manifest=manifest,
        scip=scip,
        lsp_script=lsp,
        base=temporary / "base.rl",
    )


def portable_normalized_view(view: GraphView, root: Path) -> Any:
    """JSON-compatible normalized graph with the checkout root replaced."""
    root_text = root.resolve().as_posix()

    def scrub(value: Any) -> Any:
        if isinstance(value, str):
            if "/typeshed/" in value:
                return "<typeshed>/" + value.rsplit("/typeshed/", 1)[1]
            if value == root_text:
                return "<root>"
            if value.startswith(root_text + "/"):
                return "<root>/" + value[len(root_text) + 1 :]
            return value
        if isinstance(value, Mapping):
            return {str(scrub(key)): scrub(item) for key, item in value.items()}
        if isinstance(value, (tuple, list)):
            return [scrub(item) for item in value]
        return value

    portable = scrub(normalize_view(view))
    return json.loads(json.dumps(portable, ensure_ascii=False, sort_keys=True))


def _canonical_scalar(value: Any) -> tuple[Any, ...]:
    """Type-tagged scalar with a deterministic total ordering."""
    if value is None:
        return ("null",)
    if isinstance(value, bool):
        return ("bool", value)
    if isinstance(value, int):
        return ("int", value)
    if isinstance(value, float):
        return ("float", repr(value))
    if isinstance(value, str):
        return ("str", value)
    return (type(value).__name__, repr(value))


def _is_node_value(value: Any) -> bool:
    if isinstance(value, Mapping):
        return "labels" in value and "properties" in value
    return hasattr(value, "labels") and hasattr(value, "properties")


def _is_relationship_value(value: Any) -> bool:
    if isinstance(value, Mapping):
        return "type" in value and "properties" in value and any(
            key in value for key in ("start_node", "end_node", "start_node_id", "end_node_id", "id")
        )
    return hasattr(value, "type") and hasattr(value, "properties") and (
        hasattr(value, "start_node") or hasattr(value, "start_node_id")
    )


def _node_parts(value: Any) -> tuple[Any, Mapping[str, Any]]:
    if isinstance(value, Mapping):
        return value.get("labels") or (), value.get("properties") or {}
    return value.labels, value.properties


def _canonical_node(value: Any) -> tuple[Any, ...]:
    labels, props = _node_parts(value)
    return (
        "node",
        tuple(sorted(str(label) for label in labels)),
        _canon_props(props),
    )


def _node_tokens(value: Any) -> tuple[Any, ...]:
    tokens = []
    if isinstance(value, Mapping):
        candidates = (value.get("element_id"), value.get("id"))
    else:
        candidates = (getattr(value, "element_id", None), getattr(value, "id", None))
    for token in candidates:
        if token is not None and token not in tokens:
            tokens.append(token)
    return tuple(tokens)


def _node_index(rows: list[dict[str, Any]]) -> dict[Any, Any]:
    """Map workspace-local node tokens to semantic nodes within one result."""
    ambiguous = object()
    index: dict[Any, Any] = {}
    for row in rows:
        for value in row.values():
            if not _is_node_value(value):
                continue
            semantic = _canonical_node(value)
            for token in _node_tokens(value):
                if token in index and index[token] is not ambiguous and index[token] != semantic:
                    index[token] = ambiguous
                else:
                    index[token] = semantic
    return {token: value for token, value in index.items() if value is not ambiguous}


def _endpoint_semantic(raw: Any, nodes: Mapping[Any, Any]) -> tuple[Any, ...]:
    if _is_node_value(raw):
        return ("endpoint", _canonical_node(raw))
    if isinstance(raw, Mapping):
        tokens = (raw.get("element_id"), raw.get("id"))
    elif isinstance(raw, (str, int)):
        tokens = (raw,)
    else:
        tokens = (getattr(raw, "element_id", None), getattr(raw, "id", None))
    for token in tokens:
        if token is not None and token in nodes:
            return ("endpoint", nodes[token])
    return ("endpoint-unresolved",)


def _relationship_endpoint(value: Any, side: str, nodes: Mapping[Any, Any]) -> tuple[Any, ...]:
    if isinstance(value, Mapping):
        raw = value.get(f"{side}_node", value.get(f"{side}_node_id"))
    else:
        raw = getattr(value, f"{side}_node", getattr(value, f"{side}_node_id", None))
    return _endpoint_semantic(raw, nodes)


def _canonical_relationship(value: Any, nodes: Mapping[Any, Any]) -> tuple[Any, ...]:
    if isinstance(value, Mapping):
        kind = value.get("type")
        props = value.get("properties") or {}
    else:
        kind = value.type
        props = value.properties
    return (
        "relationship",
        str(kind),
        _relationship_endpoint(value, "start", nodes),
        _relationship_endpoint(value, "end", nodes),
        _canon_props(props),
    )


def _canon_props(props: Mapping[str, Any]) -> tuple[tuple[str, Any], ...]:
    return tuple(
        sorted(
            (str(key), _canonical_value(value, key=str(key)))
            for key, value in props.items()
        )
    )


def _canonical_value(
    value: Any,
    *,
    key: str | None = None,
    nodes: Mapping[Any, Any] | None = None,
) -> Any:
    """Convert engine values to immutable, type-distinct semantic values."""
    if _is_node_value(value):
        return _canonical_node(value)
    if _is_relationship_value(value):
        return _canonical_relationship(value, nodes or {})
    if isinstance(value, Mapping):
        return tuple(
            sorted(
                (str(item_key), _canonical_value(item, key=str(item_key), nodes=nodes))
                for item_key, item in value.items()
            )
        )
    if key is not None and key.lower().endswith("labels") and isinstance(value, (list, tuple)):
        return ("labels", tuple(sorted(str(item) for item in value)))
    if isinstance(value, (list, tuple)):
        return ("sequence", tuple(_canonical_value(item, nodes=nodes) for item in value))
    if isinstance(value, (set, frozenset)):
        return ("set", tuple(sorted(_canonical_value(item, nodes=nodes) for item in value)))
    return _canonical_scalar(value)


def canonical_rows(rows: Iterable[Mapping[str, Any]]) -> tuple[tuple[tuple[str, Any], ...], ...]:
    """Canonical row multiset: sorted for comparison, duplicates retained."""
    materialized = [dict(row) for row in rows]
    nodes = _node_index(materialized)
    canonical = []
    for row in materialized:
        items = []
        for key, value in row.items():
            if str(key).lower() in _ENGINE_ID_KEYS:
                continue
            items.append((str(key), _canonical_value(value, key=str(key), nodes=nodes)))
        canonical.append(tuple(sorted(items, key=lambda item: item[0])))
    return tuple(sorted(canonical))


def coverage_report(view: GraphView) -> dict[str, Any]:
    """Stable label/type/property coverage for one materialized graph."""
    nodes, edges = view.materialize()
    labels: Counter[str] = Counter()
    edge_types: Counter[str] = Counter()
    node_props: Counter[str] = Counter()
    edge_props: Counter[str] = Counter()
    files = 0
    for node in nodes.values():
        labels.update(sorted(node.labels))
        node_props.update(sorted(node.props))
        if "File" in node.labels:
            files += 1
    for edge in edges.values():
        edge_types[edge.type] += 1
        edge_props.update(sorted(edge.props))
    return {
        "files": files,
        "node_count": len(nodes),
        "edge_count": len(edges),
        "labels": dict(sorted(labels.items())),
        "edge_types": dict(sorted(edge_types.items())),
        "node_properties": dict(sorted(node_props.items())),
        "edge_properties": dict(sorted(edge_props.items())),
    }


def _rebuild_once(inputs: ComparisonInputs) -> dict[str, Any]:
    started = time.perf_counter()
    view, stage_timings = rebuild(
        inputs.root,
        inputs.scip,
        lambda: ScriptedLsp(inputs.lsp_script),
        parallel=False,
    )
    workspace_seconds = time.perf_counter() - started
    stamped, revision = stamp_revision(view, inputs.root)
    wall_seconds = time.perf_counter() - started
    return {
        "view": stamped,
        "revision": revision,
        "workspace_seconds": workspace_seconds,
        "publication_seconds": None,
        "wall_seconds": wall_seconds,
        "stage_timings": dict(sorted(stage_timings.items())),
        "coverage": coverage_report(stamped),
    }


def compare_rebuilds(
    inputs: ComparisonInputs, *, publish_first: bool = False
) -> dict[str, Any]:
    """Rebuild twice from identical inputs and compare canonical output.

    Workspace execution and publication are measured separately. Publication is
    opt-in because the comparison itself is a read-only evaluation lane.
    """
    if not inputs.scip.is_file():
        raise ValueError(f"missing pinned SCIP input: {inputs.scip}")
    if not inputs.lsp_script.is_file():
        raise ValueError(f"missing pinned LSP input: {inputs.lsp_script}")
    expected = {row["path"]: (row["bytes"], row["sha256"]) for row in inputs.manifest}
    actual = {row["path"]: (row["bytes"], row["sha256"]) for row in source_manifest(inputs.root)}
    if actual != expected:
        raise ValueError("source files differ from the comparison manifest")

    first = _rebuild_once(inputs)
    if publish_first:
        publication_started = time.perf_counter()
        publish_view(first["view"], inputs.base)
        first["publication_seconds"] = time.perf_counter() - publication_started
        first["wall_seconds"] += first["publication_seconds"]
    second = _rebuild_once(inputs)
    equal_content = normalize_view(first["view"]) == normalize_view(second["view"])
    equal_coverage = first["coverage"] == second["coverage"]
    return {
        "first": {key: value for key, value in first.items() if key != "view"},
        "second": {key: value for key, value in second.items() if key != "view"},
        "equal_content": equal_content,
        "equal_coverage": equal_coverage,
    }
