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


def test_graph_read_protocol_accepts_snapshot_reader(typing_dir: Path) -> None:
    check_typing(
        typing_dir,
        """
        from cerberus_bench.reflex.adapters.relate.store import _SnapshotReader
        from cerberus_bench.reflex.ports.pipeline.stage import GraphReadProtocol

        def accepts(reader: GraphReadProtocol) -> None: ...

        def check(reader: _SnapshotReader) -> None:
            accepts(reader)
        """,
        (("accepts(42)", "bad-argument-type"),),
    )
