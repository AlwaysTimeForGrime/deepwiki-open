"""Compute networkx/igraph analytics on the reflex-self CALLS graph and
stamp them onto nodes as properties, mirroring the Aura GDS property set.

Metrics (Aura parity where semantics match):
  pagerank, eigenvector, betweenness, closeness,
  inDegree, outDegree, callSites,
  triangles, clustering, core,
  scc, sccSize, component, componentSize,
  isArticulation, bridgeCut, isBridge,
  louvain, leiden, spectralEmbedding

Skipped vs Aura: articleRank (GDS-only), node2vec/graphEmbedding
(no node2vec lib; spectralEmbedding covers the embedding role).
"""

from __future__ import annotations

import shutil
import sys
import time
from collections import Counter
from pathlib import Path

import numpy as np
import scipy.sparse as sp
import scipy.sparse.linalg as spla

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

SNAP = "data/relate/reflex-self.rl"
BAK = "data/relate/reflex-self-pre-analytics.rl"
EMB_DIMS = 16
BATCH = 500


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def extract() -> tuple[dict[int, dict], list[tuple[int, int]], Counter]:
    import relate

    db = relate.connect(SNAP)
    nodes = {}
    for row in db.execute(
        "MATCH (n) RETURN id(n) AS nid, labels(n) AS labels, "
        "n.name AS name, n.path AS path"
    ):
        nodes[row["nid"]] = {
            "labels": tuple(row["labels"] or ()),
            "name": row["name"],
            "path": row["path"],
        }
    pairs = Counter()
    incident = set()
    for row in db.execute(
        "MATCH (a)-[r:CALLS]->(b) RETURN id(a) AS s, id(b) AS e"
    ):
        s, e = row["s"], row["e"]
        pairs[(s, e)] += 1
        incident.add(s)
        incident.add(e)
    db.close()
    return nodes, pairs, incident


def main() -> None:
    if not Path(BAK).exists():
        shutil.copy(SNAP, BAK)
        log(f"backup -> {BAK}")

    import networkx as nx

    t0 = time.perf_counter()
    nodes, pairs, incident = extract()
    log(f"extracted {len(nodes)} nodes, {sum(pairs.values())} CALLS rels "
        f"({len(pairs)} unique) in {time.perf_counter()-t0:.1f}s; "
        f"{len(incident)} analytic nodes")

    ids = sorted(incident)
    idx = {nid: i for i, nid in enumerate(ids)}
    n = len(ids)

    G = nx.DiGraph()
    G.add_nodes_from(ids)
    G.add_edges_from(pairs.keys())
    G.remove_edges_from(nx.selfloop_edges(G))  # recursive calls: no analytic value
    call_out = Counter()
    call_in = Counter()
    for (s, e), c in pairs.items():
        call_out[s] += c
        call_in[e] += c

    props: dict[int, dict] = {nid: {} for nid in ids}

    def stamp(name: str, values: dict) -> None:
        for nid, v in values.items():
            if nid in props:
                props[nid][name] = v
        log(f"  {name}: {len(values)} values")

    # ---- directed centrality ----
    t = time.perf_counter()
    stamp("pagerank", nx.pagerank(G, alpha=0.85, max_iter=200))
    log(f"pagerank {time.perf_counter()-t:.1f}s")

    t = time.perf_counter()
    try:
        stamp("eigenvector", nx.eigenvector_centrality(G, max_iter=500, tol=1e-4))
    except Exception as exc:
        log(f"eigenvector failed: {exc}")
    log(f"eigenvector {time.perf_counter()-t:.1f}s")

    t = time.perf_counter()
    stamp("betweenness", nx.betweenness_centrality(G, normalized=True))
    log(f"betweenness {time.perf_counter()-t:.1f}s")

    t = time.perf_counter()
    stamp("closeness", nx.closeness_centrality(G))
    log(f"closeness {time.perf_counter()-t:.1f}s")

    stamp("inDegree", {nid: G.in_degree(nid) for nid in ids})
    stamp("outDegree", {nid: G.out_degree(nid) for nid in ids})
    stamp("callSites", {nid: call_in[nid] + call_out[nid] for nid in ids})

    # ---- undirected structure ----
    Gu = G.to_undirected()

    t = time.perf_counter()
    tri = nx.triangles(Gu)
    stamp("triangles", {k: v for k, v in tri.items()})
    stamp("clustering", nx.clustering(Gu))
    stamp("core", nx.core_number(Gu))
    log(f"triangles/clustering/core {time.perf_counter()-t:.1f}s")

    arts = set(nx.articulation_points(Gu))
    stamp("isArticulation", {nid: nid in arts for nid in ids})

    bridges = list(nx.bridges(Gu))
    bcount = Counter()
    for a, b in bridges:
        bcount[a] += 1
        bcount[b] += 1
    stamp("bridgeCut", {nid: bcount.get(nid, 0) for nid in ids})
    stamp("isBridge", {nid: bcount.get(nid, 0) > 0 for nid in ids})
    log(f"articulation={len(arts)} bridges={len(bridges)}")

    # ---- components ----
    t = time.perf_counter()
    sccs = list(nx.strongly_connected_components(G))
    scc_id: dict[int, int] = {}
    for i, comp in enumerate(sccs):
        for nid in comp:
            scc_id[nid] = i
    stamp("scc", scc_id)
    stamp("sccSize", {nid: len(sccs[scc_id[nid]]) for nid in ids})
    wccs = list(nx.weakly_connected_components(G))
    comp_id: dict[int, int] = {}
    for i, comp in enumerate(wccs):
        for nid in comp:
            comp_id[nid] = i
    stamp("component", comp_id)
    stamp("componentSize", {nid: len(wccs[comp_id[nid]]) for nid in ids})
    log(f"scc={len(sccs)} wcc={len(wccs)} ({time.perf_counter()-t:.1f}s)")

    # ---- communities: louvain (nx) + leiden (igraph) ----
    t = time.perf_counter()
    comms = nx.community.louvain_communities(Gu, seed=42, resolution=1.0)
    louvain = {}
    for i, comp in enumerate(comms):
        for nid in comp:
            if nid in props:
                louvain[nid] = i
    stamp("louvain", louvain)
    log(f"louvain {len(comms)} communities ({time.perf_counter()-t:.1f}s)")

    t = time.perf_counter()
    import igraph as ig

    edges_list = [(idx[s], idx[e]) for s, e in pairs if s != e]
    g_ig = ig.Graph(n=n, edges=edges_list, directed=False)
    part = g_ig.community_leiden()
    leiden = {ids[i]: int(m) for i, m in enumerate(part.membership)}
    stamp("leiden", leiden)
    log(f"leiden {max(part.membership)+1} communities ({time.perf_counter()-t:.1f}s)")

    # ---- spectral embedding (scipy, normalized adjacency) ----
    t = time.perf_counter()
    rows = [idx[s] for s, e in pairs]
    cols = [idx[e] for s, e in pairs]
    data = [1.0] * len(pairs)
    A = sp.csr_matrix((data, (rows, cols)), shape=(n, n))
    A = A + A.T
    A.data[:] = 1.0  # binarize
    deg = np.asarray(A.sum(axis=1)).ravel()
    dinv = np.where(deg > 0, 1.0 / np.sqrt(np.maximum(deg, 1e-12)), 0.0)
    D = sp.diags(dinv)
    An = (D @ A @ D).tocsc()
    k = min(EMB_DIMS + 1, n - 2)
    try:
        vals, vecs = spla.eigsh(An, k=k, which="LA", tol=1e-4, maxiter=5000)
        order = np.argsort(vals)[::-1]
        emb = vecs[:, order[1 : EMB_DIMS + 1]]  # skip trivial top vector
        emb = emb / (np.linalg.norm(emb, axis=1, keepdims=True) + 1e-12)
        emb_map = {ids[i]: emb[i].tolist() for i in range(n)}
        stamp("spectralEmbedding", emb_map)
    except Exception as exc:
        log(f"spectral embedding failed: {exc}")
    log(f"spectralEmbedding {EMB_DIMS}d ({time.perf_counter()-t:.1f}s)")

    # ---- write back ----
    t = time.perf_counter()
    import relate

    PROP_NAMES = [
        "pagerank", "eigenvector", "betweenness", "closeness",
        "inDegree", "outDegree", "callSites",
        "triangles", "clustering", "core",
        "scc", "sccSize", "component", "componentSize",
        "isArticulation", "bridgeCut", "isBridge",
        "louvain", "leiden", "spectralEmbedding",
    ]
    db = relate.connect(SNAP)
    items = sorted(props.items())
    written = 0
    for start in range(0, len(items), BATCH):
        chunk = items[start : start + BATCH]
        rows = [
            {"nid": nid, **{k: v for k, v in p.items() if v is not None}}
            for nid, p in chunk
        ]
        sets = ", ".join(f"n.{k} = row.{k}" for k in PROP_NAMES)
        db.execute(
            f"UNWIND $rows AS row MATCH (n) WHERE id(n) = row.nid SET {sets}",
            {"rows": rows},
        ).consume()
        written += len(rows)
        log(f"  wrote {written}/{len(items)}")
    db.close()
    log(f"write-back done in {time.perf_counter()-t:.1f}s")

    # ---- verify ----
    db = relate.connect(SNAP)
    n_props = 0
    for row in db.execute(
        "MATCH (n) WHERE n.pagerank IS NOT NULL RETURN count(n) AS c"
    ):
        n_props = row["c"]
    sample = list(
        db.execute(
            "MATCH (n:Function) WHERE n.pagerank IS NOT NULL "
            "RETURN n.name AS name, n.pagerank AS pr, n.louvain AS lv, "
            "n.leiden AS ld, n.core AS core ORDER BY n.pagerank DESC LIMIT 5"
        )
    )
    db.close()
    log(f"verified: {n_props} nodes carry analytics props")
    for r in sample:
        log(f"  {dict(r)}")


if __name__ == "__main__":
    main()
