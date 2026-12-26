"""Export a laid-out Reflex .rl snapshot for the reflex-web viewer.

Run from reflex-web with the bench environment:

    uv run --project ../bench --locked --extra test python scripts/export_graph.py \
        --snapshot ../bench/data/relate/reflex-self-layout.rl --out public/graph.json
"""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import TypedDict

from cerberus_bench.reflex.adapters.relate.store import RelateStore
from cerberus_bench.reflex.model.graph.identity import encode_node_key
from cerberus_bench.reflex.model.graph.layout import canonical_layout_json, stored_layout

LABEL_COLORS = {
    "Function": "#4e79a7", "Class": "#f28e2b", "Variable": "#e15759",
    "Module": "#76b7b2", "File": "#59a14f", "Chunk": "#edc948",
    "ExternalFunction": "#b07aa1", "ExternalClass": "#ff9da7",
    "Repository": "#8cd17d", "ReflexRevision": "#bab0ac",
}
EDGE_COLORS = {
    "CALLS": "#4e79a7", "CALLS_EXTERNAL": "#b07aa1", "CONTAINS": "#bbbbbb",
    "CHUNK_OF": "#e8c84a", "REFERENCES": "#59a14f",
    "REFERENCES_EXTERNAL": "#86bcb6", "IMPORTS": "#f28e2b",
    "INSTANTIATES": "#e15759", "DECLARES": "#9c755f",
    "DECORATED_BY": "#d37295", "RAISES": "#499894",
    "INHERITS": "#8cd17d", "OVERRIDES": "#bab0ac", "EVAL_TYPE": "#ffbe7d",
}

# Analytics props carried through to the web tooltip (absent on most nodes).
ANALYTICS_PROPS = (
    "pagerank", "dagLevel", "core", "inCycle", "louvain", "leiden",
    "callSites", "inDegree", "outDegree", "katzCentrality",
    "harmonicCentrality", "authorityScore", "hubScore", "effectiveSize",
    "localConstraint", "diversity", "eccentricity", "componentDiameter",
    "subgraphCentrality", "weightedPagerank", "betweenness", "closeness",
    "eigenvector", "triangles", "clustering", "sccSize", "componentSize",
)


class SnapshotEntry(TypedDict):
    id: str
    file: str
    meta: dict[str, str | int]


def export(snapshot: Path, out: Path) -> SnapshotEntry:
    if snapshot.resolve() == out.resolve() or (
        snapshot.is_file() and out.is_file() and snapshot.samefile(out)
    ):
        raise ValueError("export to a path separate from the input snapshot")
    manifest = out.parent / "snapshots.json"
    if manifest.resolve() == out.resolve() or (
        manifest.is_file() and out.is_file() and manifest.samefile(out)
    ):
        raise ValueError("export to a path separate from the snapshot manifest")
    store = RelateStore()
    reference = store.reference_for_path(snapshot)
    graph = store.open(reference)
    coordinates = stored_layout(graph)
    records = graph.nodes()
    ordered_keys = sorted(records, key=canonical_layout_json)
    indices = {key: str(index) for index, key in enumerate(ordered_keys)}

    nodes = []
    for key in ordered_keys:
        props = records[key].props
        primary = str(key[0])
        index = indices[key]
        x, y = coordinates[key]
        name = (props.get("name") or props.get("qualified_name")
                or props.get("path") or index)
        path = props.get("path") or ""
        line = props.get("line_number")
        loc = f"{path}:{line}" if path and line is not None else path
        rank = props.get("pagerank")
        pr = rank if isinstance(rank, (int, float)) else None
        raw_label = f"{primary} {name}\n{loc}"
        if pr is not None:
            raw_label += (f"\npagerank={pr:.5f} dagLevel={props.get('dagLevel')} "
                          f"core={props.get('core')} inCycle={props.get('inCycle')}")
        node = {
            "key": index,
            "nodeKey": encode_node_key(key),
            "x": x,
            "y": y,
            # sigma v4 screen-space size ≈ radius in px; keep hubs modest
            "size": max(1.5, min(8.0, 1.5 + (pr or 0.0) * 600)),
            "color": LABEL_COLORS.get(primary, "#999999"),
            "label": str(name)[:50],
            "rawLabel": raw_label,
            "group": primary,
            "path": path,
        }
        for k in ANALYTICS_PROPS:
            if props.get(k) is not None:
                node[k] = props[k]
        nodes.append(node)

    endpoints = sorted(
        (int(indices[edge.start]), int(indices[edge.end]), edge.type)
        for edge in graph.edges().values()
    )
    edges = [
        {
            "key": f"{start}->{end}:{index}",
            "source": str(start),
            "target": str(end),
            "size": 0.5,
            "color": EDGE_COLORS.get(kind, "#cccccc"),
            "relType": kind,
        }
        for index, (start, end, kind) in enumerate(endpoints)
    ]

    meta: dict[str, str | int] = {
        "snapshot": snapshot.name,
        "hash": reference.artifact_id[:12],
        "artifactId": reference.artifact_id,
        "generated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "nodeCount": len(nodes),
        "edgeCount": len(edges),
    }
    encoded = json.dumps({
        "meta": meta,
        "nodes": nodes,
        "edges": edges,
    }, separators=(",", ":"), allow_nan=False)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(encoded, encoding="utf-8")
    print(f"wrote {out}: {len(nodes)} nodes, {len(edges)} edges "
          f"({out.stat().st_size / 1e6:.1f} MB)")
    return {"id": out.stem, "file": out.name, "meta": meta}


def update_manifest(public_dir: Path, entry: SnapshotEntry) -> None:
    manifest_path = public_dir / "snapshots.json"
    manifest: dict[str, list[SnapshotEntry]]
    if manifest_path.exists():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    else:
        manifest = {"snapshots": []}
    snaps = [s for s in manifest["snapshots"] if s["id"] != entry["id"]]
    snaps.append(entry)
    manifest["snapshots"] = snaps
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(f"manifest: {len(snaps)} snapshot(s)")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--snapshot", type=Path,
                    default=Path("../bench/data/relate/reflex-self-layout.rl"))
    ap.add_argument("--name", default=None,
                    help="output stem (default: snapshot stem, e.g. graph-reflex-self.json)")
    ap.add_argument("--out", type=Path, default=None,
                    help="explicit output path (overrides --name)")
    args = ap.parse_args()

    snap = args.snapshot.resolve()
    if args.out:
        out = args.out.resolve()
    else:
        stem = args.name or f"graph-{snap.stem}"
        out = (Path(__file__).resolve().parent.parent / "public" / f"{stem}.json")
    try:
        entry = export(snap, out)
    except (OSError, ValueError) as error:
        ap.error(str(error))
    update_manifest(out.parent, entry)


if __name__ == "__main__":
    main()
