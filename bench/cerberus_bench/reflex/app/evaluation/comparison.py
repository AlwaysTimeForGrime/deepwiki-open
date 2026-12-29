"""Deterministic comparison inputs and engine-independent rebuild equality."""

from __future__ import annotations

import hashlib
import json
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import ReadOnly, TypedDict, TypeGuard

from ...helpers.lsp import ScriptedLsp
from ...model.graph.canonical import (
    canonical_rows,
    normalize_view,
    portable_normalized_view,
)
from ...model.graph.revision import GraphRecordsSource, _graph_records
from ...model.graph.snapshot import GraphSnapshot, SnapshotTarget
from ...model.scip.index import ScipIndex
from ..pipeline.build import rebuild, stamp_revision
from ...ports.graph.store import GraphStore
from ...ports.lsp import LspClient
from ...ports.scip.ingestion import ScipDecoder

_SKIP_DIRS = {".venv", "__pycache__", "_build", "data"}


class ManifestRow(TypedDict):
    """One pinned source file: root-relative path, byte size, and digest."""

    path: ReadOnly[str]
    bytes: ReadOnly[int]
    sha256: ReadOnly[str]


class CoverageReport(TypedDict):
    """Label/edge/property coverage counts for a materialized graph."""

    files: int
    node_count: int
    edge_count: int
    labels: dict[str, int]
    edge_types: dict[str, int]
    node_properties: dict[str, int]
    edge_properties: dict[str, int]


class RebuildSideSummary(TypedDict):
    """Serializable metrics for one rebuild pass."""

    revision: str
    workspace_seconds: float
    publication_seconds: float | None
    wall_seconds: float
    stage_timings: dict[str, float]
    coverage: CoverageReport


class ComparisonReport(TypedDict):
    """Top-level report returned by :func:`compare_rebuilds`."""

    first: RebuildSideSummary
    second: RebuildSideSummary
    equal_content: bool
    equal_coverage: bool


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
    """Root-relative Python file manifest with content digests."""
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
    """Materialize checkout-specific copies of saved comparison inputs."""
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


def coverage_report(view: GraphRecordsSource) -> CoverageReport:
    """Stable label/type/property coverage for one materialized graph."""
    nodes, edges = _graph_records(view)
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
    lsp_factory: Callable[[Path], LspClient],
) -> tuple[GraphRecordsSource, RebuildSideSummary]:
    started = time.perf_counter()
    view, stage_timings = rebuild(
        inputs.root,
        inputs.index,
        lambda: lsp_factory(inputs.lsp_script),
        parallel=False,
    )
    workspace_seconds = time.perf_counter() - started
    stamped, revision = stamp_revision(view, inputs.root)
    wall_seconds = time.perf_counter() - started
    summary: RebuildSideSummary = {
        "revision": revision,
        "workspace_seconds": workspace_seconds,
        "publication_seconds": None,
        "wall_seconds": wall_seconds,
        "stage_timings": dict(sorted(stage_timings.items())),
        "coverage": coverage_report(stamped),
    }
    return stamped, summary


def compare_rebuilds(
    inputs: ComparisonInputs,
    *,
    publish_first: bool = False,
    graph_store: GraphStore | None = None,
    lsp_factory: Callable[[Path], LspClient] | None = None,
) -> ComparisonReport:
    """Rebuild twice from identical inputs and compare canonical output."""
    if not inputs.scip.is_file():
        raise ValueError(f"missing pinned SCIP input: {inputs.scip}")
    if not inputs.lsp_script.is_file():
        raise ValueError(f"missing pinned LSP input: {inputs.lsp_script}")
    if publish_first and graph_store is None:
        raise ValueError("graph_store is required when publish_first=True")
    expected = {row["path"]: (row["bytes"], row["sha256"]) for row in inputs.manifest}
    actual = {row["path"]: (row["bytes"], row["sha256"]) for row in source_manifest(inputs.root)}
    if actual != expected:
        raise ValueError("source files differ from the comparison manifest")

    resolve_lsp = lsp_factory or (lambda path: ScriptedLsp(path))
    first_view, first_summary = _rebuild_once(inputs, resolve_lsp)
    if publish_first:
        assert graph_store is not None
        publication_started = time.perf_counter()
        graph_store.publish(
            GraphSnapshot.from_graph(first_view),
            SnapshotTarget(inputs.base),
        )
        pub_secs = time.perf_counter() - publication_started
        first_summary["publication_seconds"] = pub_secs
        first_summary["wall_seconds"] += pub_secs
    second_view, second_summary = _rebuild_once(inputs, resolve_lsp)
    equal_content = normalize_view(first_view) == normalize_view(second_view)
    equal_coverage = first_summary["coverage"] == second_summary["coverage"]
    return {
        "first": first_summary,
        "second": second_summary,
        "equal_content": equal_content,
        "equal_coverage": equal_coverage,
    }


__all__ = [
    "ComparisonInputs",
    "ComparisonReport",
    "CoverageReport",
    "ManifestRow",
    "RebuildSideSummary",
    "canonical_rows",
    "compare_rebuilds",
    "coverage_report",
    "pinned_comparison_inputs",
    "portable_normalized_view",
    "source_manifest",
]
