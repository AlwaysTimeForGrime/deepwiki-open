"""Paired positive/negative pyrefly probes for object-boundary hardening."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

import pytest

from support.typing_probe import check_typing


@pytest.fixture
def typing_dir() -> Iterator[Path]:
    with TemporaryDirectory(ignore_cleanup_errors=True) as directory:
        yield Path(directory)


def test_scip_boundaries_reject_unnarrowed_objects(typing_dir: Path) -> None:
    check_typing(
        typing_dir,
        """
        from pathlib import Path

        from cerberus_bench.reflex.model.scip.index import (
            ScipDocument,
            ScipIndex,
            ScipOccurrence,
        )
        from cerberus_bench.reflex.nodes import extract_nodes, occ_range

        occ = ScipOccurrence("sym().", symbol_roles=1, range=(0, 1, 2))
        line, col, end = occ_range(occ)
        index = ScipIndex(documents=(ScipDocument("a.py", (occ,)),))
        rows, files = extract_nodes(index, Path("/repo"))
        """,
        (
            ("occ_range(object())", "bad-argument-type"),
            ("extract_nodes(object(), Path('/repo'))", "bad-argument-type"),
            ("extract_nodes(index, object())", "bad-argument-type"),
        ),
    )


def test_query_session_boundaries(typing_dir: Path) -> None:
    check_typing(
        typing_dir,
        """
        from pathlib import Path
        from typing import Any

        from cerberus_bench.reflex.structure import derive_dispatch

        class FakeSession:
            def run(self, query: str, **params: Any) -> Any: ...

        derive_dispatch(FakeSession(), Path("."))
        """,
        (
            ("derive_dispatch(object(), Path('.'))", "bad-argument-type"),
            ("derive_dispatch(FakeSession(), object())", "bad-argument-type"),
        ),
    )


def test_publish_boundaries_reject_unnarrowed_objects(typing_dir: Path) -> None:
    check_typing(
        typing_dir,
        """
        from pathlib import Path
        from typing import Any

        from cerberus_bench.reflex.app.pipeline.working_graph import GraphView
        from cerberus_bench.reflex.publish import (
            normalize_db,
            publish_view,
            read_view,
            write_view,
        )

        class FakeRows:
            def __iter__(self) -> Any: ...
            def consume(self) -> None: ...

        class FakeDb:
            def execute(
                self, query: str, params: dict[str, Any] | None = None
            ) -> FakeRows: ...
            def close(self) -> None: ...

        view = GraphView.empty()
        db = FakeDb()
        write_view(view, db)
        read_view(db)
        normalize_db(db)
        publish_view(view, Path("out.rl"))
        """,
        (
            ("write_view(object(), db)", "bad-argument-type"),
            ("write_view(view, object())", "bad-argument-type"),
            ("read_view(object())", "bad-argument-type"),
            ("normalize_db(object())", "bad-argument-type"),
            ("publish_view(object(), Path('out.rl'))", "bad-argument-type"),
        ),
    )


def test_pilot_write_patterns_are_discriminated(typing_dir: Path) -> None:
    check_typing(
        typing_dir,
        """
        from cerberus_bench.reflex.pilot import writes_conflict

        assert writes_conflict(("prop", frozenset({"Function"}), "sig"), ("edge", "CALLS")) is False
        assert writes_conflict(("node", "ExternalClass"), ("node", "ExternalClass")) is True
        """,
        (
            ('writes_conflict(("bogus", "x"), ("edge", "CALLS"))', "bad-argument-type"),
            ('writes_conflict(("prop", "not-a-frozenset", "sig"), ("edge", "CALLS"))', "bad-argument-type"),
        ),
    )


def test_graph_driver_boundary_rejects_unnarrowed_objects(typing_dir: Path) -> None:
    check_typing(
        typing_dir,
        """
        from cerberus_bench.reflex.structure import main as structure_main
        from cerberus_bench.reflex.stubresolve import main as stubresolve_main
        from cerberus_bench.reflex.references import main as references_main
        """,
        (
            ("structure_main(graph_driver=object())", "bad-argument-type"),
            ("stubresolve_main(graph_driver=object())", "bad-argument-type"),
            ("references_main(graph_driver=object())", "bad-argument-type"),
        ),
    )
