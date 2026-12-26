"""Extract the reflex-self snapshot into NetworkX/igraph and compare analytics."""

from __future__ import annotations

import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from cerberus_bench.reflex.adapters.relate.session import connect_relate

SNAP = "data/relate/reflex-self.rl"


def extract() -> tuple[dict, list]:
    d = connect_relate(SNAP)
    s = d.session()
    nodes = {}
    for rec in s.run(
        "MATCH (n) RETURN id(n) AS id, labels(n) AS labels, "
        "n.name AS name, n.path AS path, n.line_number AS line"
    ):
        r = dict(rec)
        nodes[r["id"]] = {
            "labels": tuple(r["labels"] or ()),
            "name": r["name"],
            "path": r["path"],
            "line": r["line"],
        }
    edges = []
    for rec in s.run(
        "MATCH (a)-[r]->(b) RETURN id(a) AS s, type(r) AS t, id(b) AS e"
    ):
        edges.append((dict(rec)["s"], dict(rec)["t"], dict(rec)["e"]))
    d.close()
    return nodes, edges


def main() -> None:
    t0 = time.perf_counter()
    nodes, edges = extract()
    print(f"extract: {len(nodes)} nodes, {len(edges)} edges in {time.perf_counter()-t0:.1f}s")

    etypes = Counter(t for _, t, _ in edges)
    print("edge types:", dict(etypes.most_common()))

    import networkx as nx

    # Internal CALLS graph over named nodes only
    G = nx.DiGraph()
    for nid, n in nodes.items():
        G.add_node(nid, name=n["name"], path=n["path"], labels=n["labels"])
    calls = [(s, e) for s, t, e in edges if t == "CALLS"]
    G.add_edges_from(calls)
    print(f"\nCALLS digraph: {G.number_of_nodes()} nodes, {G.number_of_edges()} edges")

    # degree + pagerank
    deg = sorted(G.degree(), key=lambda kv: kv[1], reverse=True)[:15]
    print("\ntop degree:")
    for nid, dgr in deg:
        n = nodes[nid]
        print(f"  {dgr:4d}  {n['name']}  ({n['path']})")

    t0 = time.perf_counter()
    pr = nx.pagerank(G, alpha=0.85, max_iter=100)
    print(f"\npagerank ({time.perf_counter()-t0:.1f}s) top 15:")
    for nid, score in sorted(pr.items(), key=lambda kv: kv[1], reverse=True)[:15]:
        n = nodes[nid]
        print(f"  {score:.5f}  {n['name']}  ({n['path']})")

    # undirected louvain communities, then check package alignment
    Gu = G.to_undirected()
    t0 = time.perf_counter()
    comms = nx.community.louvain_communities(Gu, seed=42)
    print(f"\nlouvain: {len(comms)} communities in {time.perf_counter()-t0:.1f}s")
    sizes = sorted((len(c) for c in comms), reverse=True)
    print("community sizes:", sizes[:15])

    # label each community by dominant top-level package dir
    def pkg(path: str | None) -> str:
        if not path:
            return "?"
        parts = Path(path).parts
        # .../cerberus_bench/<sub...>/file.py
        try:
            i = parts.index("cerberus_bench")
            return "/".join(parts[i + 1 : i + 3]) or "cerberus_bench"
        except ValueError:
            return parts[-2] if len(parts) > 1 else "?"

    print("\ncommunity -> dominant package:")
    for i, c in enumerate(sorted(comms, key=len, reverse=True)[:10]):
        pkgs = Counter(pkg(nodes[nid]["path"]) for nid in c)
        top = ", ".join(f"{p}:{n}" for p, n in pkgs.most_common(3))
        names = [nodes[nid]["name"] for nid in list(c)[:5]]
        print(f"  C{i} size={len(c):4d}  {top}   e.g. {names}")

    # igraph comparison on the same CALLS graph
    import igraph as ig

    t0 = time.perf_counter()
    g = ig.Graph(n=len(nodes), edges=[(s, e) for s, e in calls], directed=True)
    # remap: igraph needs contiguous ids — nodes ids are already ints but sparse?
    ids = sorted(nodes)
    idx = {nid: i for i, nid in enumerate(ids)}
    g = ig.Graph(n=len(ids), edges=[(idx[s], idx[e]) for s, e in calls], directed=True)
    pr_ig = g.pagerank()
    print(f"\nigraph pagerank ({time.perf_counter()-t0:.1f}s) top 10:")
    order = sorted(range(len(ids)), key=lambda i: pr_ig[i], reverse=True)[:10]
    for i in order:
        n = nodes[ids[i]]
        print(f"  {pr_ig[i]:.5f}  {n['name']}  ({n['path']})")

    t0 = time.perf_counter()
    ug = g.as_undirected()
    part = ug.community_multilevel()
    print(f"\nigraph multilevel: {len(part.membership) and max(part.membership)+1} communities in {time.perf_counter()-t0:.1f}s")


if __name__ == "__main__":
    main()
