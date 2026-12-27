"""Probe igraph LGL parameter variants on a reflex .rl snapshot.

Measures crowding (mean nearest-neighbor distance / layout span) and
component bounding-box area for candidate repulsion/gravity settings, using
the same per-component + shelf-pack strategy as
cerberus_bench.reflex.layout.

Run with the bench venv (has relate + igraph):

    ../bench/.venv/Scripts/python scripts/probes/probe_layout_params.py \
        --snapshot ../bench/data/relate/reflex-self-layout.rl
"""

from __future__ import annotations

import argparse
import random
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

SNAP = Path("../bench/data/relate/reflex-self-layout.rl").resolve()

# name -> kwargs overrides for Graph.layout_lgl
VARIANTS = {
    "area-x8": {"area_scale": 8.0},
    "area-x16": {"area_scale": 16.0},
    "area-x32": {"area_scale": 32.0},
    "area-x16+hot": {"area_scale": 16.0, "maxiter": 400, "coolexp": 3.5},
    "area-x16-cold": {"area_scale": 16.0, "coolexp": 1.5},
}

BASE = dict(maxiter=200, coolexp=2.5)


def nn_stats(coords, min_component=2):
    """Crowding metrics over multi-node components only — singletons are
    trivially placeable by the shelf packer and would only add noise."""
    import numpy as np

    pts = np.array(
        [p for p in coords if p is not None and p != (0.0, 0.0)],
        dtype=float,
    )
    if len(pts) == 0:
        return 0.0, 0.0, 0.0
    dists = []
    for i in range(len(pts)):
        d = ((pts - pts[i]) ** 2).sum(axis=1)
        d[i] = np.inf
        dists.append(float(np.sqrt(d.min())))
    mean_nn = sum(dists) / len(dists)
    span = float(max(np.ptp(pts[:, 0]), np.ptp(pts[:, 1])))
    return mean_nn, span, mean_nn / span if span else 0.0


def run_variant(g, comps, variant):
    import igraph

    rep_scale = variant.pop("repulserad_scale", 1.0)
    area_scale = variant.pop("area_scale", 1.0)
    coords: list[tuple[float, float] | None] = [None] * g.vcount()
    boxes = []
    for vertices in comps:
        if len(vertices) == 1:
            coords[vertices[0]] = (0.0, 0.0)
            boxes.append((1.0, 1.0))
            continue
        comp = g.induced_subgraph(vertices)
        n = len(vertices)
        kw = dict(BASE, **variant)
        if rep_scale != 1.0 or area_scale != 1.0:
            area = area_scale * n * n
            kw["area"] = area
            # LGL default repulserad = sqrt(area) * n — scale it directly
            kw["repulserad"] = rep_scale * (area ** 0.5) * n
        res = comp.layout_lgl(root=vertices.index(min(vertices)), **kw)
        pts = [tuple(p) for p in res.coords]
        for v, p in zip(vertices, pts, strict=True):
            coords[v] = p
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        boxes.append((max(xs) - min(xs) + 1.0, max(ys) - min(ys) + 1.0))
    return coords, boxes


def main():
    import igraph
    import relate

    ap = argparse.ArgumentParser()
    ap.add_argument("--snapshot", type=Path, default=SNAP)
    args = ap.parse_args()

    db = relate.connect(str(args.snapshot))
    raw_nodes = [dict(r) for r in db.execute("MATCH (n) RETURN id(n) AS nid")]
    raw_edges = [dict(r) for r in db.execute(
        "MATCH (a)-[r]->(b) RETURN id(a) AS s, id(b) AS e")]
    db.close()
    n = len(raw_nodes)
    idx = {r["nid"]: i for i, r in enumerate(raw_nodes)}
    edges = [(idx[r["s"]], idx[r["e"]]) for r in raw_edges]
    print(f"graph: {n} nodes, {len(edges)} edges", flush=True)

    g = igraph.Graph(n=n, edges=edges, directed=False)
    groups: dict[int, list[int]] = {}
    for i, c in enumerate(g.connected_components().membership):
        groups.setdefault(c, []).append(i)
    comps = sorted(groups.values(), key=min)
    print(f"components: {len(comps)}, largest: {max(len(c) for c in comps)}",
          flush=True)

    igraph.set_random_number_generator(random.Random(42))
    try:
        for name, variant in VARIANTS.items():
            t0 = time.time()
            coords, boxes = run_variant(g, comps, dict(variant))
            mean_nn, span, ratio = nn_stats(coords)
            comp_area = sum(w * h for w, h in boxes)
            print(f"{name:>14}: nn={mean_nn:8.2f} span={span:10.1f} "
                  f"ratio={ratio:.4f} compArea={comp_area:14.0f} "
                  f"({time.time() - t0:.1f}s)", flush=True)
    finally:
        igraph.set_random_number_generator(random)


if __name__ == "__main__":
    main()
