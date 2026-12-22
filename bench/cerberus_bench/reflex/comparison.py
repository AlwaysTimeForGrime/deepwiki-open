"""Deterministic comparison inputs and engine-independent result equality.

The analyzer/workspace evaluations compare semantics rather than storage:
engine element IDs are discarded, row order is canonicalized without dropping
duplicate rows, and graph coverage is reported independently of publication.
"""

from __future__ import annotations

import hashlib
import time
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Mapping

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


def _canon_props(props: Mapping[str, Any]) -> tuple[tuple[str, Any], ...]:
    return tuple(sorted((str(key), _canonical_value(value)) for key, value in props.items()))


def _canonical_value(value: Any) -> Any:
    """Convert engine values to immutable semantic values.

    Relate nodes/relationships are duck-typed because ``relate`` is an optional
    test dependency. OCG returns plain dictionaries whose ``id`` and endpoint
    IDs are invocation-local; those fields are removed while labels, type and
    properties remain semantic comparison content.
    """
    if isinstance(value, Mapping):
        keys = set(value)
        if "labels" in keys and "properties" in keys:
            return (
                "node",
                tuple(sorted(str(label) for label in value.get("labels") or ())),
                _canon_props(value.get("properties") or {}),
            )
        if "type" in keys and "properties" in keys and (
            "start_node_id" in keys or "end_node_id" in keys or "id" in keys
        ):
            return (
                "relationship",
                str(value.get("type")),
                _canon_props(value.get("properties") or {}),
            )
        return tuple(sorted((str(key), _canonical_value(item)) for key, item in value.items()))
    if hasattr(value, "labels") and hasattr(value, "properties"):
        return (
            "node",
            tuple(sorted(str(label) for label in value.labels)),
            _canon_props(value.properties),
        )
    if hasattr(value, "type") and hasattr(value, "properties") and hasattr(value, "start_node"):
        return (
            "relationship",
            str(value.type),
            _canon_props(value.properties),
        )
    if isinstance(value, (list, tuple)):
        return tuple(_canonical_value(item) for item in value)
    if isinstance(value, (set, frozenset)):
        return tuple(sorted(_canonical_value(item) for item in value))
    return value


def canonical_rows(rows: Iterable[Mapping[str, Any]]) -> tuple[tuple[tuple[str, Any], ...], ...]:
    """Canonical row multiset: sorted for comparison, duplicates retained."""
    canonical = []
    for row in rows:
        items = []
        for key, value in dict(row).items():
            if str(key).lower() in _ENGINE_ID_KEYS:
                continue
            items.append((str(key), _canonical_value(value)))
        canonical.append(tuple(sorted(items)))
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
