"""Orchestrate the graph-native rebuild and revision stamping."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from pathlib import Path

from ...app.evidence import source_fingerprint
from ...model.graph.canonical import portable_normalized_view
from ...model.graph.changes import UpsertNode
from ...model.pipeline.stage import StageContext
from ...model.scip.index import ScipIndex
from ...ports.lsp import LspClient
from .runner import run_batches
from .seed import seed_view
from .stages import (
    DeriveCallShapes,
    DeriveChunks,
    DeriveContext,
    DeriveCpg,
    DeriveExternalScip,
    DeriveReferences,
    DeriveStructure,
    DeriveStubResolve,
    DeriveVerify,
    default_stages,
)
from .working_graph import GraphView


def rebuild(
    root: Path,
    index: ScipIndex,
    lsp_factory: Callable[[], LspClient],
    *,
    budget: int = 800,
    parallel: bool = False,
) -> tuple[GraphView, dict[str, float]]:
    """Run seed + local/boundary graph-native stages and return the verified view."""
    root = root.resolve()
    seed = seed_view(index, root)
    fingerprint = source_fingerprint(seed)
    stage_context = StageContext(root=root, scip=index)
    local_names = ["spans", "calls", "enrich", "imports", "params", "external"]
    stages_by_name = default_stages(lsp_factory=lsp_factory)
    stage_list = [stages_by_name[name] for name in local_names]
    boundary_stages = [
        DeriveExternalScip(),
        DeriveStubResolve(),
        DeriveReferences(),
        DeriveCallShapes(),
        DeriveChunks(budget=budget),
        DeriveStructure(),
        DeriveContext(),
        DeriveCpg(),
        DeriveVerify(),
    ]
    view, timings = run_batches(
        seed,
        [stage_list, boundary_stages],
        stage_context,
        parallel=frozenset({0}) if parallel else frozenset(),
    )
    verify_report = view.meta.get("verify")
    if isinstance(verify_report, dict) and verify_report.get("ok") is False:
        raise ValueError(
            "verify failed: "
            f"{verify_report.get('imports', {}).get('failures', 0)} bad imports, "
            f"{verify_report.get('chunks', {}).get('invalid', 0)} invalid chunks, "
            f"{verify_report.get('typed_props', {}).get('violations', 0)} "
            "typed-prop violations"
        )
    result = view
    if source_fingerprint(result) != fingerprint:
        raise ValueError("indexed sources changed during the build")
    return result, timings


def stamp_revision(view: GraphView, root: Path) -> tuple[GraphView, str]:
    """Stamp a deterministic ``ReflexRevision`` node onto the verified graph."""
    fingerprint = source_fingerprint(view)
    payload = json.dumps(
        (fingerprint, portable_normalized_view(view, root)),
        ensure_ascii=False,
        separators=(",", ":"),
    )
    revision = hashlib.sha256(payload.encode()).hexdigest()
    key = ("ReflexRevision", revision)
    return view.apply(
        UpsertNode(
            key,
            frozenset({"ReflexRevision"}),
            {
                "revision": revision,
                "root": root.as_posix(),
                "source_fingerprint": fingerprint,
                "runtime_status": "pending",
            },
        )
    ), revision


__all__ = ["rebuild", "stamp_revision"]
