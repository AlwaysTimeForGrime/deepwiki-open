"""Static seam guards for Reflex port boundaries."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

from support.typing_probe import check_typing


@pytest.fixture
def typing_dir() -> Iterator[Path]:
    with TemporaryDirectory(ignore_cleanup_errors=True) as directory:
        yield Path(directory)


def test_graph_read_protocol_accepts_working_view(typing_dir: Path) -> None:
    check_typing(
        typing_dir,
        """
        from cerberus_bench.reflex.app.pipeline.working_graph import GraphView
        from cerberus_bench.reflex.ports.pipeline.stage import GraphReadProtocol

        def accepts(reader: GraphReadProtocol) -> None: ...

        view = GraphView.empty()
        accepts(view)
        """,
        (
            ("accepts(object())", "bad-argument-type"),
            ('accepts("not a graph")', "bad-argument-type"),
        ),
    )


def test_node_props_reject_non_property_values(typing_dir: Path) -> None:
    check_typing(
        typing_dir,
        """
        from cerberus_bench.reflex.model.graph.records import Node

        node = Node(frozenset({"Function"}), {"name": "f", "tags": ["a"]})
        """,
        (
            (
                'Node(frozenset({"Function"}), {"name": "f", "bad": {"nested": 1}})',
                "bad-assignment",
            ),
        ),
    )


def test_canonical_entry_points_reject_non_graph_sources(typing_dir: Path) -> None:
    check_typing(
        typing_dir,
        """
        from cerberus_bench.reflex.app.pipeline.working_graph import GraphView
        from cerberus_bench.reflex.model.graph.canonical import (
            canonical_rows,
            normalize_view,
        )

        view = GraphView.empty()
        normalized = normalize_view(view)
        rows = canonical_rows([{"path": "a.py", "bytes": 1}])
        """,
        (
            ("normalize_view(42)", "bad-argument-type"),
            ('normalize_view({"nodes": {}, "edges": {}})', "bad-argument-type"),
            ("canonical_rows(42)", "bad-argument-type"),
        ),
    )


def test_canonical_typeguard_narrows_node_values(typing_dir: Path) -> None:
    check_typing(
        typing_dir,
        """
        from cerberus_bench.reflex.model.graph.canonical import (
            _canonical_node,
            _is_node_value,
        )

        def accepts_node(value: object) -> None:
            if _is_node_value(value):
                _canonical_node(value)
        """,
        (("_canonical_node(object())", "bad-argument-type"),),
    )


def test_graph_driver_session_returns_graph_session(typing_dir: Path) -> None:
    check_typing(
        typing_dir,
        """
        import neo4j

        from cerberus_bench.reflex.adapters.neo4j import Neo4jDriver, Neo4jGraphDriver
        from cerberus_bench.reflex.adapters.relate.session import RelateGraphDriver
        from cerberus_bench.reflex.ports.cypher.executor import Executor, TransactionRunner
        from cerberus_bench.reflex.ports.cypher.session import (
            GraphDriver,
            GraphSession,
        )

        def accepts(driver: GraphDriver) -> GraphSession:
            return driver.session(database="neo4j")

        def check_neo4j(driver: neo4j.Driver) -> None:
            accepts(driver)

        def check_relate(driver: RelateGraphDriver) -> None:
            accepts(driver)

        def check_adapter(driver: Neo4jGraphDriver, adapter: Neo4jDriver) -> None:
            accepts(driver)
            executor: Executor = adapter
            runner: TransactionRunner = adapter

        class BadDriver:
            def session(self, *, database: str = "") -> int:
                return 1

            def close(self) -> None: ...
        """,
        (
            ("accepts(object())", "bad-argument-type"),
            ("accepts(BadDriver())", "bad-argument-type"),
        ),
    )


def test_graph_read_protocol_accepts_snapshot_reader(typing_dir: Path) -> None:
    check_typing(
        typing_dir,
        """
        from cerberus_bench.reflex.adapters.snapshot_reader import SnapshotReader
        from cerberus_bench.reflex.ports.pipeline.stage import GraphReadProtocol

        def accepts(reader: GraphReadProtocol) -> None: ...

        def check(reader: SnapshotReader) -> None:
            accepts(reader)
        """,
        (("accepts(42)", "bad-argument-type"),),
    )


def test_static_analyzer_protocol_accepts_treeloom_adapter(typing_dir: Path) -> None:
    check_typing(
        typing_dir,
        """
        from cerberus_bench.reflex.adapters.analyzers.treeloom import TreeloomAdapter
        from cerberus_bench.reflex.ports.analyzers import StaticAnalyzer

        def accepts(analyzer: StaticAnalyzer) -> str:
            return analyzer.analyzer

        accepts(TreeloomAdapter())

        class MissingNormalize:
            analyzer = "broken"
            def capture(self, request: object) -> object: ...
        """,
        (
            ("accepts(object())", "bad-argument-type"),
            ("accepts(MissingNormalize())", "bad-argument-type"),
        ),
    )
