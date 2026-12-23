"""Composition root for the local snapshot build.

``python -m cerberus_bench.reflex.build --target`` and
``python -m cerberus_bench.reflex.pipeline`` both land here: this module owns
the build wiring — argument parsing, SCIP dispatch, LSP client construction,
rebuild, revision stamping, and publication — and is the only place that
constructs the concrete SCIP and store adapters. ``app.pipeline`` itself
stays free of CLI-facing adapter construction.
"""

from __future__ import annotations

import argparse
import json
import os
import time
from pathlib import Path
from typing import TYPE_CHECKING

from .. import pipeline
from ..external import Lsp
from ..lsp_script import ScriptedLsp
from ..model.graph.snapshot import GraphSnapshot, SnapshotTarget
from ..publish import publish_view

if TYPE_CHECKING:
    from ..ports.graph.store import GraphStore
    from ..ports.scip.ingestion import ScipDecoder, ScipGenerator


def run(
    argv: list[str] | None = None,
    *,
    generator: ScipGenerator | None = None,
    decoder: ScipDecoder | None = None,
    graph_store: GraphStore | None = None,
) -> int:
    """Orchestrate one local build with the injected adapters.

    ``graph_store=None`` keeps the compatibility ``publish_view`` fallback
    for direct ``pipeline.main`` callers; composition roots inject the
    ``GraphStore`` through ``main``.
    """
    parser = argparse.ArgumentParser(
        description=(
            "Rebuild and publish the static Reflex graph "
            "with an invocation-local store."
        )
    )
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--scip", type=Path)
    parser.add_argument("--target", type=Path, required=True)
    parser.add_argument("--lsp-script", type=Path)
    parser.add_argument("--parallel", action="store_true")
    parser.add_argument("--budget", type=int, default=800)
    parser.add_argument("--measure", type=Path)
    args = parser.parse_args(argv)
    if args.measure is not None and args.measure.resolve() == args.target.resolve():
        parser.error("--measure and --target must name different files")
    root = args.root.resolve()
    start = time.perf_counter()
    if args.scip is None:
        if generator is None:
            parser.error("--scip requires a decoder, or inject a ScipGenerator")
        index = generator.generate(root)
    else:
        if decoder is None:
            parser.error("--scip requires a ScipDecoder")
        index = decoder.decode(args.scip, expected_root=root)

    def lsp_factory():
        if args.lsp_script:
            return ScriptedLsp(args.lsp_script)
        lsp = Lsp(root)
        try:
            lsp.request(
                "initialize",
                {
                    "processId": os.getpid(),
                    "rootUri": root.as_uri(),
                    "capabilities": {
                        "textDocument": {
                            "callHierarchy": {"dynamicRegistration": False}
                        }
                    },
                    "workspaceFolders": [{"uri": root.as_uri(), "name": root.name}],
                },
            )
            lsp.notify("initialized", {})
        except Exception:
            lsp.close()
            raise
        return lsp

    view, timings = pipeline.rebuild(
        root,
        index,
        lsp_factory,
        budget=args.budget,
        parallel=args.parallel,
    )
    view, revision = pipeline.stamp_revision(view, root)
    snapshot = GraphSnapshot.from_graph(view)
    publish_start = time.perf_counter()
    if graph_store is None:
        publish_view(snapshot, Path(args.target))
    else:
        graph_store.publish(snapshot, SnapshotTarget(Path(args.target)))
    timings["publish"] = time.perf_counter() - publish_start
    report = {
        "revision": revision,
        "base_queryable_seconds": time.perf_counter() - start,
        "stages": timings,
        "external": view.meta["external"],
    }
    if args.measure:
        args.measure.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report))
    return 0


def main(
    argv: list[str] | None = None,
    *,
    generator: ScipGenerator | None = None,
    decoder: ScipDecoder | None = None,
    graph_store: GraphStore | None = None,
) -> int:
    """Run the graph-native local build with production adapters.

    Args:
        argv: Pipeline arguments (``--root``, ``--scip``, ``--target``, ...).
        generator: Optional SCIP generator override; defaults to Pyrefly.
        decoder: Optional SCIP decoder override; defaults to Pyrefly.
        graph_store: Optional snapshot store override; defaults to Relate.
    """
    from ..adapters.relate.store import RelateStore
    from ..adapters.scip.decode import PyreflyScipDecoder
    from ..adapters.scip.pyrefly_index import PyreflyScipGenerator

    return run(
        argv,
        generator=PyreflyScipGenerator() if generator is None else generator,
        decoder=PyreflyScipDecoder() if decoder is None else decoder,
        graph_store=RelateStore() if graph_store is None else graph_store,
    )


if __name__ == "__main__":
    raise SystemExit(main())
