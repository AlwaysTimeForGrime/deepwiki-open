"""Derive visualization coordinates into a separate published Reflex snapshot."""

import argparse
import json
import time
from pathlib import Path

from ..adapters.relate.store import RelateStore
from ..app.pipeline.runner import run_sequential
from ..app.pipeline.stages.derive_layout import STAMPED_GRAPH, DeriveLayout
from ..app.pipeline.working_graph import GraphView
from ..model.graph.snapshot import GraphSnapshot, SnapshotTarget
from ..model.pipeline.stage import StageContext
from ..ports.graph.store import GraphStore
from ..ports.pipeline.layout import LayoutEngine


def main(
    argv: list[str] | None = None,
    *,
    graph_store: GraphStore | None = None,
    engine: LayoutEngine | None = None,
) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", required=True, type=Path)
    parser.add_argument("--target", required=True, type=Path)
    parser.add_argument(
        "--full",
        action="store_true",
        help="rebuild the whole snapshot instead of patching the base artifact",
    )
    args = parser.parse_args(argv)
    base = args.base.resolve()
    target = args.target.resolve()
    if base == target or (base.is_file() and target.is_file() and base.samefile(target)):
        parser.error("publish layout to a separate .rl snapshot")
    if target.suffix != ".rl" or not target.parent.is_dir():
        parser.error("--target must be an .rl file in an existing directory")
    store = graph_store if graph_store is not None else RelateStore()
    if engine is None:
        from ..adapters.igraph_layout import compute_hierarchical_layout

        engine = compute_hierarchical_layout
    try:
        source = store.reference_for_path(base)
        reader = store.open(source)
        revision = reader.base_revision()
        if revision is None:
            raise ValueError("layout requires a stamped snapshot")
        graph = GraphView.from_reader(reader)
        labels = frozenset(label for node in reader.nodes().values() for label in node.labels)
        updated, timings = run_sequential(
            graph, [DeriveLayout(engine, labels)], StageContext(base.parent),
            available=frozenset({STAMPED_GRAPH}),
        )
        publish_started = time.perf_counter()
        ref = store.publish_derived(
            source, GraphSnapshot.from_graph(updated, revision), SnapshotTarget(target),
            full=args.full,
        )
        timings["publish"] = time.perf_counter() - publish_started
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps({
        "revision": revision.revision, "artifact_id": ref.artifact_id,
        "nodes": len(reader.nodes()), "edges": len(reader.edges()), "stages": timings,
    }))
    return 0


__all__ = ["main"]


if __name__ == "__main__":
    raise SystemExit(main())
