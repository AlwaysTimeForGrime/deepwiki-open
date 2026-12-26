"""Read-only acceptance check for a quiescent, enriched Neo4j restore.

Set NEO4J_URI, NEO4J_USERNAME, NEO4J_PASSWORD, and optionally NEO4J_DATABASE.
From bench/ in PowerShell, run:

    $env:REFLEX_NEO4J_ACCEPTANCE = '1'
    uv run --project . --locked --extra test python -B -m pytest -o addopts= -p no:cacheprovider tests/test_reflex_neo4j_acceptance.py -v -s
"""

import os
from pathlib import Path

import pytest

from cerberus_bench.reflex.adapters.neo4j import Neo4jDriver, Neo4jRecord, read_snapshot
from cerberus_bench.reflex.adapters.neo4j.snapshot import snapshot_reader
from cerberus_bench.reflex.adapters.relate.store import RelateStore
from cerberus_bench.reflex.model.graph.canonical import normalize_view
from cerberus_bench.reflex.model.graph.records import node_key_of
from cerberus_bench.reflex.model.graph.snapshot import SnapshotTarget
from cerberus_bench.reflex.model.graph.traversal import subgraph
from cerberus_bench.reflex.ports.cypher.record import CypherRecord
from cerberus_bench.reflex.ports.graph.store import UnstampedSnapshotError

_INVENTORY = """
MATCH (f:Function)
WHERE f.reflex_purpose IS NOT NULL
RETURN f.reflex_iter AS annotationIteration,
       f.reflex_model AS model,
       count(*) AS functions,
       count(DISTINCT f.reflex_role) AS distinctRoles
ORDER BY annotationIteration DESC, functions DESC
"""

_INTERNAL_CALLS = """
MATCH p=(a:Function)-[:CALLS]->(b:Function)
WHERE a.louvain <> b.louvain
  AND (a.isArticulation = true OR b.isArticulation = true)
WITH DISTINCT p, a, b
ORDER BY a.pagerank DESC, b.pagerank DESC
LIMIT 20
RETURN a.name AS caller_name,
       a.relative_path AS caller_path,
       a.line_number AS caller_line,
       a.louvain AS caller_louvain,
       a.pagerank AS caller_pagerank,
       a.isArticulation AS caller_articulation,
       b.name AS callee_name,
       b.relative_path AS callee_path,
       b.line_number AS callee_line,
       b.louvain AS callee_louvain,
       b.pagerank AS callee_pagerank,
       b.isArticulation AS callee_articulation
ORDER BY caller_pagerank DESC, callee_pagerank DESC
"""

_EXTERNAL_CALLS = """
MATCH (f:Function)-[r:CALLS_EXTERNAL]->(e:ExternalFunction)
WHERE f.louvain IS NOT NULL
WITH e, count(DISTINCT f.louvain) AS communities,
     count(DISTINCT f) AS callers, count(r) AS observations
RETURN coalesce(e.qualified_name, e.name) AS dependency,
       communities, callers, observations
ORDER BY communities DESC, callers DESC, dependency
LIMIT 15
"""

_PARALLEL = """
MATCH (a)-[r]->(b)
WITH a, b, type(r) AS kind, count(*) AS total
WHERE total > 1
ORDER BY elementId(a), elementId(b), kind
LIMIT 1
RETURN labels(a) AS a_labels, properties(a) AS a_props,
       labels(b) AS b_labels, properties(b) AS b_props, kind, total
"""

_PROPERTY = """
MATCH (n)
WHERE n[$property] IS NOT NULL
WITH n ORDER BY elementId(n) LIMIT 1
RETURN labels(n) AS labels, properties(n) AS props, n[$property] AS sample
"""


def _query(driver: Neo4jDriver, query: str, **params: object) -> list[CypherRecord]:
    statement = f"CYPHER 5\n{query.strip()}"
    return driver.read_transact(lambda tx: list(tx.execute(statement, params)))


def _one(driver: Neo4jDriver, query: str, **params: object) -> CypherRecord:
    rows = _query(driver, query, **params)
    assert len(rows) == 1, query
    return rows[0]


@pytest.mark.integration
@pytest.mark.skipif(
    os.environ.get("REFLEX_NEO4J_ACCEPTANCE") != "1",
    reason="opt-in live Neo4j acceptance check",
)
def test_reflex_neo4j_acceptance(tmp_path: Path) -> None:
    with Neo4jDriver.from_env() as driver:
        assert _one(driver, "RETURN 1 AS probe")["probe"] == 1
        print(f"Database {os.getenv('NEO4J_DATABASE') or 'neo4j'} supported explicit Cypher 5")

        queries = (
            ("annotation inventory", _INVENTORY, {
                "annotationIteration", "model", "functions", "distinctRoles",
            }, None),
            ("cross-community CALLS", _INTERNAL_CALLS, {
                f"{endpoint}_{field}"
                for endpoint in ("caller", "callee")
                for field in ("name", "path", "line", "louvain", "pagerank", "articulation")
            }, 20),
            ("CALLS_EXTERNAL aggregation", _EXTERNAL_CALLS, {
                "dependency", "communities", "callers", "observations",
            }, 15),
        )
        for name, query, columns, limit in queries:
            rows = _query(driver, query)
            assert rows, name
            if limit is not None:
                assert len(rows) <= limit
            for row in rows:
                assert isinstance(row, Neo4jRecord)
                assert set(row) == columns
                assert all(
                    value is None or type(value) in (bool, int, float, str)
                    for value in row.values()
                )
            print(f"{name}: {len(rows)} rows")

        snapshot = read_snapshot(driver)
        node_total = _one(driver, "MATCH (n) RETURN count(*) AS total")["total"]
        edge_total = _one(driver, "MATCH ()-[r]->() RETURN count(*) AS total")["total"]
        assert len(snapshot.nodes) == node_total > 0
        assert len(snapshot.edges) == edge_total > 0
        print(f"Neo4j and snapshot: {node_total} nodes, {edge_total} relationships")

        group = _one(driver, _PARALLEL)
        start = node_key_of(group["a_labels"], group["a_props"])
        end = node_key_of(group["b_labels"], group["b_props"])
        kind = group["kind"]
        parallel_count = sum(
            edge.start == start and edge.end == end and edge.type == kind
            for edge in snapshot.edges.values()
        )
        assert parallel_count == group["total"] > 1
        print(f"Parallel {kind} group: {parallel_count} relationships")

        for prop in ("reflex_purpose", "louvain", "node2vec", "graphEmbedding"):
            sample = _one(driver, _PROPERTY, property=prop)
            key = node_key_of(sample["labels"], sample["props"])
            value = sample["sample"]
            assert value is not None and snapshot.nodes[key].props[prop] == value
            print(f"{prop}: matched {key!r}")

        reader = snapshot_reader(driver)
    assert len(reader.nodes()) == node_total
    assert len(reader.edges()) == edge_total
    assert normalize_view(reader) == normalize_view(snapshot)
    assert reader.base_revision() == snapshot.base_revision
    assert sum(edge.end == end for edge in reader.outgoing(start, types=frozenset({kind}))) == parallel_count
    assert normalize_view(reader.subgraph([start])) == normalize_view(
        subgraph(snapshot.nodes, snapshot.edges, [start], base_revision=snapshot.base_revision)
    )

    store = RelateStore()
    target = SnapshotTarget(tmp_path / "aura.rl")
    if snapshot.base_revision is None:
        with pytest.raises(UnstampedSnapshotError):
            store.publish(snapshot, target)
        assert not target.path.exists()
        print("Unstamped snapshot: Relate publication raised UnstampedSnapshotError")
    else:
        reopened = store.open(store.publish(snapshot, target))
        assert reopened.base_revision() == snapshot.base_revision
        assert normalize_view(reopened) == normalize_view(snapshot)
        print("Stamped snapshot: canonical Relate publish/reopen comparison passed")
