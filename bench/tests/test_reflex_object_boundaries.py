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


def test_neo4j_snapshot_boundary_narrows_objects(typing_dir: Path) -> None:
    check_typing(
        typing_dir,
        """
        from cerberus_bench.reflex.adapters.neo4j import Neo4jDriver, read_snapshot
        from cerberus_bench.reflex.model.graph.records import PropertyValue, is_property_value

        def store(value: PropertyValue) -> None: ...

        def check(driver: Neo4jDriver, raw: object) -> None:
            read_snapshot(driver)
            if is_property_value(raw):
                store(raw)
        """,
        (
            ("read_snapshot(object())", "bad-argument-type"),
            ("store(object())", "bad-argument-type"),
        ),
    )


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
        from cerberus_bench.reflex.helpers.nodes import extract_nodes, occ_range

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

        from cerberus_bench.reflex.ports.cypher.session import QuerySession

        def derive_dispatch(session: QuerySession, root: Path) -> tuple[int, int]:
            return (0, 0)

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
        from cerberus_bench.reflex.adapters.relate.publish import (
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


def test_write_claim_patterns_are_discriminated(typing_dir: Path) -> None:
    check_typing(
        typing_dir,
        """
        from cerberus_bench.reflex.model.pipeline.stage import WriteClaim

        assert WriteClaim.for_prop({"Function"}, "sig").conflicts_with(WriteClaim.for_edge("CALLS")) is False
        assert WriteClaim.for_node("ExternalClass").conflicts_with(WriteClaim.for_node("ExternalClass")) is True
        """,
        (
            ('WriteClaim("bogus", frozenset({"Function"}))', "bad-argument-type"),
            ('WriteClaim("prop", "not-a-frozenset", "sig")', "bad-argument-type"),
        ),
    )


def test_relate_exec_and_single_result_boundaries(typing_dir: Path) -> None:
    check_typing(
        typing_dir,
        """
        from typing import Any

        from cerberus_bench.reflex.adapters.neo4j.helpers import single_int, single_record
        from cerberus_bench.reflex.adapters.relate.snapshot import (
            read_snapshot,
            write_snapshot,
        )
        from cerberus_bench.reflex.model.graph.snapshot import GraphSnapshot

        class FakeResult:
            def __iter__(self) -> Any: ...
            def consume(self) -> None: ...
            def single(self) -> Any: ...

        class FakeDb:
            def execute(
                self, query: str, params: dict[str, Any] | None = None
            ) -> FakeResult: ...

        snapshot = GraphSnapshot(nodes={}, edges={}, base_revision=None)
        db = FakeDb()
        write_snapshot(snapshot, db)
        read_snapshot(db)
        single_int(FakeResult())
        single_record(FakeResult())
        """,
        (
            ("write_snapshot(snapshot, object())", "bad-argument-type"),
            ("read_snapshot(object())", "bad-argument-type"),
            ("single_int(object())", "bad-argument-type"),
            ("single_record(object())", "bad-argument-type"),
        ),
    )


def test_runtime_probe_callbacks_are_typed(typing_dir: Path) -> None:
    check_typing(
        typing_dir,
        """
        from pathlib import Path

        from cerberus_bench.reflex.adapters.runtime.probe import (
            RuntimeProbeAdapter,
        )

        def capture(root: Path, workload: list[str]) -> tuple[list[dict[str, object]], int]:
            return [], 0

        def worker(python: str, names: list[str]) -> dict[str, dict[str, object]]:
            return {}

        adapter = RuntimeProbeAdapter(trace_capture=capture, signature_worker=worker)
        """,
        (
            ("RuntimeProbeAdapter(trace_capture=object())", "bad-argument-type"),
            ("RuntimeProbeAdapter(signature_worker=object())", "bad-argument-type"),
        ),
    )


def test_workspace_write_row_helpers(typing_dir: Path) -> None:
    check_typing(
        typing_dir,
        """
        from cerberus_bench.reflex.app.evaluation.write_segment import (
            _unmatched_callshape_rows,
            _written_count,
        )
        from cerberus_bench.reflex.app.pipeline.working_graph import GraphView

        view = GraphView.empty()
        _written_count([{"n": 1}])
        _unmatched_callshape_rows(view, [{"path": "/a.py"}])
        _unmatched_callshape_rows(view, None)
        """,
        (
            ("_written_count(object())", "bad-argument-type"),
            ("_unmatched_callshape_rows(view, object())", "bad-argument-type"),
            ("_unmatched_callshape_rows(object(), [])", "bad-argument-type"),
        ),
    )


def test_graph_driver_boundary_rejects_unnarrowed_objects(typing_dir: Path) -> None:
    check_typing(
        typing_dir,
        """
        from cerberus_bench.reflex.adapters.neo4j.helpers import open_driver
        from cerberus_bench.reflex.ports.cypher.session import GraphDriver

        def use_driver(driver: GraphDriver | None = None) -> None:
            with open_driver(driver):
                pass
        """,
        (
            ("open_driver(object())", "bad-argument-type"),
            ("use_driver(object())", "bad-argument-type"),
        ),
    )


def test_analyzer_evidence_boundaries_reject_unnarrowed_objects(typing_dir: Path) -> None:
    check_typing(
        typing_dir,
        """
        from pathlib import Path

        from cerberus_bench.reflex.app.evidence.analyzers import (
            apply_analyzer_evidence,
            bind_analyzer_evidence,
            indexed_source_snapshot,
        )
        from cerberus_bench.reflex.app.pipeline.working_graph import GraphView
        from cerberus_bench.reflex.model.evidence import EvidenceBatch
        from cerberus_bench.reflex.ports.analyzers import SourceSnapshot

        view = GraphView.empty()
        source = SourceSnapshot.from_paths("p", [])
        batch = EvidenceBatch(
            artifact_identity="a",
            source_fingerprint=source.source_fingerprint,
            endpoints=(),
            claims=(),
            coverage={},
            diagnostics={},
        )
        indexed = indexed_source_snapshot(view, project="p")
        bound = bind_analyzer_evidence(view, "rev", indexed, batch)
        apply_analyzer_evidence(view, "rev", bound)
        """,
        (
            ('indexed_source_snapshot(object(), project="p")', "bad-argument-type"),
            ('bind_analyzer_evidence(object(), "rev", indexed, batch)', "bad-argument-type"),
            ('bind_analyzer_evidence(view, "rev", object(), batch)', "bad-argument-type"),
            ('apply_analyzer_evidence(object(), "rev", bound)', "bad-argument-type"),
            ('apply_analyzer_evidence(view, "rev", object())', "bad-argument-type"),
        ),
    )
