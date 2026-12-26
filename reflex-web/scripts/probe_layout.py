"""Probe igraph layouts on reflex-self.rl: compare spacing metrics.

Metric: mean nearest-neighbor distance / layout extent — the ratio that
determines visual crowding once sigma auto-rescales to the viewport.
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

SNAP = Path("../bench/data/relate/reflex-self.rl").resolve()


def nn_stats(g, coords):
    import numpy as np
    pts = np.array(coords, dtype=float)
    dists = []
    for i in range(g.vcount()):
        d = ((pts - pts[i]) ** 2).sum(axis=1)
        d[i] = np.inf
        dists.append(float(np.sqrt(d.min())))
    span = float(max(np.ptp(pts[:, 0]), np.ptp(pts[:, 1])))
    return sum(dists) / len(dists), span, (sum(dists) / len(dists)) / span


def main():
    import igraph as ig
    import relate

    db = relate.connect(str(SNAP))
    raw_nodes = [dict(r) for r in db.execute("MATCH (n) RETURN id(n) AS nid")]
    raw_edges = [dict(r) for r in db.execute(
        "MATCH (a)-[r]->(b) RETURN id(a) AS s, id(b) AS e")]
    db.close()
    n = len(raw_nodes)
    idx = {r["nid"]: i for i, r in enumerate(raw_nodes)}
    g = ig.Graph(n=n, edges=[(idx[r["s"]], idx[r["e"]]) for r in raw_edges],
                 directed=False)
    print(f"graph: {n} nodes, {g.ecount()} edges")

    candidates = [
        ("LGL maxiter=200 coolexp=2.5", lambda: g.layout_lgl(
            maxiter=200, coolexp=2.5)),
        ("DrL default", lambda: g.layout_drl()),
        ("DrL maxiter=200", lambda: g.layout_drl(maxiter=200)),
    ]
    for name, fn in candidates:
        t = time.time()
        lay = fn()
        dt = time.time() - t
        mean_nn, span, ratio = nn_stats(g, lay.coords)
        print(f"{name:28s} {dt:6.1f}s  meanNN={mean_nn:9.3f}  "
              f"span={span:10.1f}  nn/span={ratio:.5f}")


if __name__ == "__main__":
    main()
