"""Second-pass analytics: metrics GDS does not offer, stamped onto
reflex-self.rl nodes alongside the first-pass Aura-parity set.

Adds: harmonicCentrality, katzCentrality, authorityScore, hubScore,
effectiveSize, localConstraint, diversity, eccentricity,
componentDiameter, dagLevel, inCycle, weightedPagerank,
subgraphCentrality.
"""

from __future__ import annotations

import sys
import time
from collections import Counter
from pathlib import Path

import numpy as np
import scipy.sparse as sp
import scipy.sparse.linalg as spla

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

SNAP = "data/relate/reflex-self.rl"
BATCH = 500


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def main() -> None:
    import networkx as nx
    from nx_stamp import extract  # reuse extractor

    t0 = time.perf_counter()
    nodes, pairs, incident = extract()
    ids = sorted(incident)
    idx = {nid: i for i, nid in enumerate(ids)}
    n = len(ids)
    log(f"graph: {n} analytic nodes, {len(pairs)} unique CALLS pairs "
        f"({time.perf_counter()-t0:.1f}s)")

    G = nx.DiGraph()
    G.add_nodes_from(ids)
    G.add_edges_from(pairs.keys())
    G.remove_edges_from(nx.selfloop_edges(G))
    Gu = G.to_undirected()

    props: dict[int, dict] = {nid: {} for nid in ids}

    def stamp(name: str, values: dict) -> None:
        for nid, v in values.items():
            if nid in props and v is not None:
                props[nid][name] = v
        log(f"  {name}: {len(values)}")

    # ---- centrality variants GDS lacks ----
    t = time.perf_counter()
    stamp("harmonicCentrality", nx.harmonic_centrality(G, nbunch=ids))
    log(f"harmonic {time.perf_counter()-t:.1f}s")

    t = time.perf_counter()
    for alpha in (0.05, 0.02, 0.01):
        try:
            stamp("katzCentrality",
                  nx.katz_centrality(G, alpha=alpha, max_iter=1000, tol=1e-6))
            break
        except Exception as exc:
            log(f"katz alpha={alpha} failed: {exc}")
    log(f"katz {time.perf_counter()-t:.1f}s")

    # weighted pagerank: parallel CALLS = call frequency
    t = time.perf_counter()
    Gw = nx.DiGraph()
    Gw.add_nodes_from(ids)
    for (s, e), c in pairs.items():
        if s != e:
            Gw.add_edge(s, e, weight=c)
    stamp("weightedPagerank", nx.pagerank(Gw, weight="weight", alpha=0.85, max_iter=200))
    log(f"weightedPagerank {time.perf_counter()-t:.1f}s")

    # ---- HITS (igraph): authority/hub ----
    t = time.perf_counter()
    import igraph as ig

    edges_list = [(idx[s], idx[e]) for s, e in pairs if s != e]
    gdir = ig.Graph(n=n, edges=edges_list, directed=True)
    auth = gdir.authority_score()
    hub = gdir.hub_score()
    stamp("authorityScore", {ids[i]: float(auth[i]) for i in range(n)})
    stamp("hubScore", {ids[i]: float(hub[i]) for i in range(n)})
    # diversity coefficient (Burt) on undirected view
    try:
        gund = gdir.as_undirected()
        div = gund.diversity()
        stamp("diversity", {ids[i]: float(div[i]) for i in range(n)})
    except Exception as exc:
        log(f"diversity failed: {exc}")
    log(f"hits+diversity {time.perf_counter()-t:.1f}s")

    # ---- structural holes (nx, undirected) ----
    t = time.perf_counter()
    try:
        stamp("effectiveSize", nx.effective_size(Gu))
        stamp("localConstraint", nx.constraint(Gu))
    except Exception as exc:
        log(f"structural holes failed: {exc}")
    log(f"structural holes {time.perf_counter()-t:.1f}s")

    # ---- distance metrics ----
    t = time.perf_counter()
    ecc = {}
    for comp in nx.connected_components(Gu):
        sub = Gu.subgraph(comp)
        if len(comp) > 1:
            ecc.update(nx.eccentricity(sub))
        else:
            for nid in comp:
                ecc[nid] = 0
    stamp("eccentricity", ecc)
    log(f"eccentricity {time.perf_counter()-t:.1f}s")

    t = time.perf_counter()
    diams = {}
    for comp in nx.weakly_connected_components(G):
        sub = G.subgraph(comp).to_undirected()
        if len(comp) > 1:
            d = nx.diameter(sub)
        else:
            d = 0
        for nid in comp:
            diams[nid] = d
    stamp("componentDiameter", diams)
    log(f"componentDiameter {time.perf_counter()-t:.1f}s")

    # ---- DAG decomposition: longest-path level + cyclic core ----
    t = time.perf_counter()
    sccs = list(nx.strongly_connected_components(G))
    scc_id = {}
    for i, comp in enumerate(sccs):
        for nid in comp:
            scc_id[nid] = i
    in_cycle = {
        nid for i, comp in enumerate(sccs)
        if len(comp) > 1 for nid in comp
    }
    # nodes with a self-loop CALLS are cyclic too
    for (s, e), c in pairs.items():
        if s == e:
            in_cycle.add(s)
    stamp("inCycle", {nid: nid in in_cycle for nid in ids})

    cond = nx.condensation(G)
    # level = longest-path distance from a source in the condensation DAG
    topo = list(nx.topological_sort(cond))
    level_of_comp: dict[int, int] = {}
    for cnode in topo:
        preds = [level_of_comp[p] for p in cond.predecessors(cnode) if p in level_of_comp]
        level_of_comp[cnode] = (max(preds) + 1) if preds else 0
    # nx 3.x condensation: nodes are component ints; mapping is node -> comp
    mapping = cond.graph["mapping"]
    dag_level = {
        nid: level_of_comp.get(mapping[nid], 0)
        for nid in ids
        if nid in mapping and mapping[nid] in level_of_comp
    }
    stamp("dagLevel", dag_level)
    log(f"dagLevel/inCycle ({len(in_cycle)} cyclic) {time.perf_counter()-t:.1f}s")

    # ---- spectral: subgraph centrality via adjacency eigsh ----
    t = time.perf_counter()
    rows = [idx[s] for s, e in pairs if s != e]
    cols = [idx[e] for s, e in pairs if s != e]
    A = sp.csr_matrix((np.ones(len(rows)), (rows, cols)), shape=(n, n))
    A = A + A.T
    A.data[:] = 1.0
    k = min(33, n - 2)
    try:
        vals, vecs = spla.eigsh(A.astype(float), k=k, which="LA",
                                tol=1e-4, maxiter=8000)
        # subgraph centrality: sum_j exp(lambda_j) * v_ij^2
        w = np.exp(np.clip(vals, -50, 50))
        sc = (vecs ** 2) @ w
        stamp("subgraphCentrality", {ids[i]: float(sc[i]) for i in range(n)})
    except Exception as exc:
        log(f"subgraphCentrality failed: {exc}")
    log(f"subgraphCentrality {time.perf_counter()-t:.1f}s")

    # ---- write back ----
    PROP_NAMES = [
        "harmonicCentrality", "katzCentrality", "weightedPagerank",
        "authorityScore", "hubScore", "diversity",
        "effectiveSize", "localConstraint",
        "eccentricity", "componentDiameter",
        "dagLevel", "inCycle", "subgraphCentrality",
    ]
    t = time.perf_counter()
    import relate

    db = relate.connect(SNAP)
    items = sorted(props.items())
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
    db.close()
    log(f"write-back {len(items)} nodes in {time.perf_counter()-t:.1f}s")

    db = relate.connect(SNAP)
    for row in db.execute(
        "MATCH (n) WHERE n.dagLevel IS NOT NULL RETURN count(n) AS c"
    ):
        log(f"verified: {row['c']} nodes carry pass-2 props")
    for row in db.execute(
        "MATCH (n:Function) WHERE n.inCycle RETURN n.name AS name, "
        "n.dagLevel AS lvl LIMIT 8"
    ):
        print("  cycle:", dict(row))
    db.close()


if __name__ == "__main__":
    main()
