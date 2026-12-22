"""Inspect a node's neighborhood in the reflex graph — read-only explorer.

Finds a node by fuzzy name/path/qualified_name match and prints its ego
network: direct edges in both directions with provenance properties, plus
optional deeper-hop label counts. Works against whichever backend the
``NEO4J_*`` env vars point at (relate Bolt or Neo4j/Aura).

    python -m cerberus_bench.reflex.inspect build_graph
    python -m cerberus_bench.reflex.inspect "reflex/calls.py" --label Function
    python -m cerberus_bench.reflex.inspect diskcache.core.Cache.set --external
"""

from __future__ import annotations

import argparse
import os

from neo4j import GraphDatabase, Session

#: Edge properties worth surfacing inline, provenance first.
EDGE_PROPS = (
    "source",
    "resolution_tier",
    "confidence",
    "confidence_label",
    "line_number",
    "arg_count",
    "receiver_kind",
    "score",
    "method",
)

NODE_PROPS = (
    "signature",
    "docstring",
    "purpose",
    "role",
    "pagerank",
    "louvain",
    "arity",
    "qualified_name",
    "module",
)


def find_nodes(s: Session, term: str, label: str | None, external: bool) -> list[dict[str, str]]:
    """Fuzzy-find candidate nodes by name/path/qualified_name substring.

    Args:
        s: Neo4j session.
        term: Substring to match.
        label: Optional node label restriction (internal nodes only).
        external: Search ExternalFunction/ExternalClass instead.

    Returns:
        Candidate rows with ``id``, ``label``, ``name`` keys.
    """
    if external:
        queries = [
            "MATCH (n:ExternalFunction) WHERE n.qualified_name CONTAINS $t "
            "RETURN n.qualified_name AS id, 'ExternalFunction' AS label, n.name AS name LIMIT 20",
            "MATCH (n:ExternalClass) WHERE n.name CONTAINS $t "
            "RETURN n.name AS id, 'ExternalClass' AS label, n.name AS name LIMIT 20",
        ]
    else:
        lab = f":{label}" if label else ""
        queries = [
            f"MATCH (n{lab}) WHERE n.name CONTAINS $t OR n.path CONTAINS $t "
            "RETURN coalesce(n.qualified_name, n.path + ':' + toString(n.line_number), n.name) AS id, "
            "labels(n)[0] AS label, n.name AS name LIMIT 20"
        ]
    rows = []
    for q in queries:
        rows.extend(dict(r) for r in s.run(q, t=term))
    return rows[:20]


def resolve(s: Session, row: dict[str, str], term: str, external: bool):
    """Re-match the chosen candidate to a live node for traversal.

    Args:
        s: Neo4j session.
        row: Candidate dict from ``find_nodes``.
        term: Original search term.
        external: Whether the candidate is an external node.

    Returns:
        The node record or ``None``.
    """
    if external:
        q = (
            "MATCH (n:ExternalFunction {qualified_name: $id}) RETURN n"
            if row["label"] == "ExternalFunction"
            else "MATCH (n:ExternalClass {name: $id}) RETURN n"
        )
        rec = s.run(q, id=row["id"]).single()
        return rec["n"] if rec else None
    q = (
        "MATCH (n) WHERE (n.name CONTAINS $t OR n.path CONTAINS $t) "
        "AND none(l IN labels(n) WHERE l IN ['ExternalFunction', 'ExternalClass']) "
        "RETURN n LIMIT 1"
    )
    if row.get("_label"):
        q = q.replace("MATCH (n)", f"MATCH (n:{row['_label']})")
    rec = s.run(q, t=term).single()
    return rec["n"] if rec else None


def edge_props(props: dict[str, object]) -> str:
    """Render interesting edge properties as ``k=v`` pairs."""
    return ", ".join(f"{k}={props[k]}" for k in EDGE_PROPS if props.get(k) is not None)


def main() -> int:
    """Locate a node and print its ego network."""
    ap = argparse.ArgumentParser()
    ap.add_argument("term", help="name/path/qualified_name substring")
    ap.add_argument("--label", default=None, help="restrict to node label")
    ap.add_argument("--external", action="store_true", help="search external nodes")
    ap.add_argument("--depth", type=int, default=1, help="hops for label counts (default 1)")
    args = ap.parse_args()

    d = GraphDatabase.driver(
        os.environ["NEO4J_URI"],
        auth=(os.environ["NEO4J_USERNAME"], os.environ["NEO4J_PASSWORD"]),
    )
    with d.session(database="neo4j") as s:
        candidates = find_nodes(s, args.term, args.label, args.external)
        if not candidates:
            print("no nodes matched")
            return 1
        if len(candidates) > 1:
            print(f"{len(candidates)} candidates:")
            for c in candidates:
                print(f"  [{c['label']}] {c['id']}  ({c['name']})")
            print("narrow the term or add --label")
            return 1

        node = candidates[0]
        node["_label"] = node["label"]
        print(f"[{node['label']}] {node['id']}")

        n = resolve(s, node, args.term, args.external)
        if n is None:
            print("  (could not re-resolve node; edges unavailable)")
            return 0

        shown = []
        for p in NODE_PROPS:
            v = n.get(p)
            if v not in (None, "", []):
                shown.append(f"{p}={str(v)[:80]}")
        if shown:
            print("  " + "; ".join(shown))

        eid = n.element_id
        rows = s.run(
            """
            MATCH (n) WHERE elementId(n) = $eid
            OPTIONAL MATCH (n)-[r]->(m)
            RETURN type(r) AS type, coalesce(m.qualified_name, m.path, m.name) AS target,
                   properties(r) AS p
            UNION
            MATCH (n) WHERE elementId(n) = $eid
            OPTIONAL MATCH (m)-[r]->(n)
            RETURN type(r) + ' <<' AS type, coalesce(m.qualified_name, m.path, m.name) AS target,
                   properties(r) AS p
            """,
            eid=eid,
        )
        seen = set()
        for r in rows:
            key = (r["type"], r["target"])
            if key in seen or r["type"] is None:
                continue
            seen.add(key)
            props = edge_props(dict(r["p"]))  # pyrefly: ignore[implicit-any-type-argument]
            suffix = f"  ({props})" if props else ""
            print(f"    -[{r['type']}]-> {r['target']}{suffix}")

        if args.depth > 1:
            counts = s.run(
                """
                MATCH (n) WHERE elementId(n) = $eid
                MATCH (n)-[*1..%d]-(m)
                UNWIND labels(m) AS l
                RETURN l AS label, count(DISTINCT m) AS c ORDER BY c DESC LIMIT 10
                """
                % args.depth,
                eid=eid,
            )
            print(f"  -- nodes within {args.depth} hop(s), by label --")
            for r in counts:
                print(f"    {r['label']}: {r['c']}")
    d.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
