"""Rebuild and publish the static Reflex graph with an invocation-local store."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from pathlib import Path

from .app.pipeline.runner import run_batches
from .app.pipeline.seed import seed_view
from .app.pipeline.stages import (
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
from .app.pipeline.working_graph import GraphView
from .app.evidence import source_fingerprint
from .model.graph.canonical import portable_normalized_view
from .model.graph.changes import UpsertNode
from .model.pipeline.stage import StageContext
from .model.scip.index import ScipIndex
from .ports.graph.store import GraphStore
from .ports.lsp import LspClient
from .ports.scip.ingestion import ScipDecoder, ScipGenerator


def rebuild(
    root: Path,
    index: ScipIndex,
    lsp_factory: Callable[[], LspClient],
    *,
    budget: int = 800,
    parallel: bool = False,
) -> tuple[GraphView, dict[str, float]]:
    # Application-entry normalization: every downstream consumer (seed,
    # stages, revision stamping) sees one resolved absolute root.
    root = root.resolve()
    seed = seed_view(index, root)
    fingerprint = source_fingerprint(seed)
    stage_context = StageContext(root=root, scip=index)
    local_names = ["spans", "calls", "enrich", "imports", "params", "external"]
    stages_by_name = default_stages(lsp_factory=lsp_factory)
    stage_list = [stages_by_name[name] for name in local_names]
    # Every stage after the local set runs graph-native on the working
    # view — SCIP external calls, stub enrichment, references, callshape,
    # chunks, structure, context, cpg, and verify — so no scratch store or
    # legacy bridge is involved anywhere in the rebuild. The runner owns
    # the artifact-availability handoff between the two batches.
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


def main(
    argv: list[str] | None = None,
    *,
    generator: ScipGenerator | None = None,
    decoder: ScipDecoder | None = None,
    graph_store: GraphStore | None = None,
) -> int:
    """Thin composition wrapper over ``cli.build.run``.

    Keeps the historical ``pipeline.main`` call contract — injected SCIP
    adapters and an optional ``graph_store`` — while the build wiring
    (arguments, LSP clients, publication) lives in the CLI layer.
    """
    from .cli.build import run

    return run(
        argv,
        generator=generator,
        decoder=decoder,
        graph_store=graph_store,
    )


__all__ = ["main", "rebuild", "stamp_revision"]


if __name__ == "__main__":
    # Composition wrapper: the module command wires the production SCIP and
    # store adapters through the CLI layer so this module stays free of
    # CLI-facing adapter construction.
    from .cli.build import main as _composition_main

    raise SystemExit(_composition_main())
