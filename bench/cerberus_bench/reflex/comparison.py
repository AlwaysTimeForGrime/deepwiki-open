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
from typing import Any, ReadOnly, TypedDict, TypeGuard

from .app.pipeline.working_graph import GraphView
from .lsp_script import ScriptedLsp
from .model.graph.canonical import (
    canonical_rows,
    normalize_view,
    portable_normalized_view,
)
from .model.graph.snapshot import GraphSnapshot, SnapshotTarget
from .model.scip.index import ScipIndex
from .pipeline import rebuild, stamp_revision
from .ports.graph.store import GraphStore
from .ports.scip.ingestion import ScipDecoder

_SKIP_DIRS = {".venv", "__pycache__", "_build", "data"}


class ManifestRow(TypedDict):
    """One pinned source file: root-relative path, byte size, and digest."""

    path: ReadOnly[str]
    bytes: ReadOnly[int]
    sha256: ReadOnly[str]


@dataclass(frozen=True)
class ComparisonInputs:
    """The pinned inputs for one graph/workspace comparison."""

    root: Path
    manifest: tuple[ManifestRow, ...]
    scip: Path
    lsp_script: Path
    base: Path
    index: ScipIndex


def source_manifest(root: Path) -> tuple[ManifestRow, ...]:
    """Root-relative Python file manifest with content digests.

    Absolute roots deliberately do not appear in the manifest, so the same
    selected files hash identically when a fixture is copied to another root.
    """
    root = root.resolve()
    rows: list[ManifestRow] = []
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


def _is_json_object(value: object) -> TypeGuard[dict[str, object]]:
    """True when ``value`` is a dict with only string keys (a JSON object)."""
    return isinstance(value, dict) and all(isinstance(k, str) for k in value)


def _field(fields: dict[str, object], key: str) -> object:
    try:
        return fields[key]
    except KeyError:
        raise ValueError(f"manifest row is missing field {key!r}") from None


def _str_field(fields: dict[str, object], key: str) -> str:
    value = _field(fields, key)
    if not isinstance(value, str):
        raise ValueError(f"manifest row field {key!r} is not a string: {value!r}")
    return value


def _int_field(fields: dict[str, object], key: str) -> int:
    value = _field(fields, key)
    if type(value) is not int:
        raise ValueError(f"manifest row field {key!r} is not an integer: {value!r}")
    return value


def _manifest_row(value: object) -> ManifestRow:
    """Validate one decoded ``manifest.json`` row into a :class:`ManifestRow`."""
    if not _is_json_object(value):
        raise ValueError(f"manifest row is not a JSON object: {value!r}")
    return {
        "path": _str_field(value, "path"),
        "bytes": _int_field(value, "bytes"),
        "sha256": _str_field(value, "sha256"),
    }


def pinned_comparison_inputs(
    workload: Path,
    root: Path,
    temporary: Path,
    *,
    decoder: ScipDecoder,
) -> ComparisonInputs:
    """Materialize checkout-specific copies of saved comparison inputs.

    The committed SCIP payload is portable: its document occurrences, symbols,
    and ordering are pinned, while only the inherently machine-specific
    ``project_root`` URI is rebound to the checkout being evaluated.
    """
    root = root.resolve()
    temporary.mkdir(parents=True, exist_ok=True)
    scip = workload / "index.scip"
    index = decoder.decode(scip, root_rebind=root)
    lsp = temporary / "lsp.json"
    lsp.write_bytes((workload / "lsp.json").read_bytes())
    raw_manifest: object = json.loads(
        (workload / "manifest.json").read_text(encoding="utf-8")
    )
    if not isinstance(raw_manifest, list):
        raise ValueError("manifest.json must contain a list of rows")
    manifest = tuple(_manifest_row(row) for row in raw_manifest)
    return ComparisonInputs(
        root=root,
        manifest=manifest,
        scip=scip,
        lsp_script=lsp,
        base=temporary / "base.rl",
        index=index,
    )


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


def _rebuild_once(
    inputs: ComparisonInputs,
) -> dict[str, Any]:
    started = time.perf_counter()
    view, stage_timings = rebuild(
        inputs.root,
        inputs.index,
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
    inputs: ComparisonInputs,
    *,
    publish_first: bool = False,
    graph_store: GraphStore | None = None,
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
        from .publish import publish_view

        publication_started = time.perf_counter()
        if graph_store is None:
            publish_view(first["view"], inputs.base)
        else:
            graph_store.publish(
                GraphSnapshot.from_graph(first["view"]),
                SnapshotTarget(inputs.base),
            )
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


__all__ = [
    "ComparisonInputs",
    "ManifestRow",
    "canonical_rows",
    "compare_rebuilds",
    "coverage_report",
    "pinned_comparison_inputs",
    "portable_normalized_view",
    "source_manifest",
]
