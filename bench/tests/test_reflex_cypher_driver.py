"""Slice 1: Cypher driver contract, Relate adapter, legacy shim, and wiring."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from cerberus_bench.reflex import pipeline
from cerberus_bench.reflex.adapters.relate.record import RelateRecord
from cerberus_bench.reflex.adapters.relate.driver import RelateDriver
from cerberus_bench.reflex.adapters.relate.store import RelateStore
from cerberus_bench.reflex.adapters.scip.decode import PyreflyScipDecoder
from cerberus_bench.reflex.app.pipeline.stages import DeriveVerify
from cerberus_bench.reflex.app.pipeline.working_graph import GraphView
from cerberus_bench.reflex.adapters.lsp import ScriptedLsp
from cerberus_bench.reflex.model.pipeline.stage import StageContext, StageResult
from cerberus_bench.reflex.ports.cypher.errors import CypherDriverError
from cerberus_bench.reflex.ports.cypher.record import CypherRecord
from cerberus_bench.reflex.ports.cypher.tx import CypherTx
from support.scip import write_index
from test_reflex_pilot_local import FIXTURE, make_index


def test_relate_driver_parameter_forwarding_and_result_semantics() -> None:
    driver = RelateDriver.connect(":memory:")
    try:
        row = driver.execute(
            "RETURN $text AS text, $values AS values",
            {"text": "hello", "values": [1, 2, 3]},
        ).single()
        assert isinstance(row, RelateRecord)
        assert isinstance(row, CypherRecord)
        assert row["text"] == "hello"
        assert list(row["values"]) == [1, 2, 3]
        assert dict(row) == {"text": "hello", "values": [1, 2, 3]}

        assert driver.execute("MATCH (n) RETURN n").single() is None

        result = driver.execute("UNWIND [1, 2, 3] AS x RETURN x ORDER BY x")
        first = result.single()
        assert first is not None and first["x"] == 1
        assert [row["x"] for row in result] == [1, 2, 3]
        assert [row["x"] for row in result] == [1, 2, 3]

        fresh = driver.execute("UNWIND [1, 2] AS x RETURN x")
        fresh.consume()
        assert list(fresh) == []

        materialized = driver.execute("UNWIND [1, 2] AS x RETURN x")
        rows = list(materialized)
        materialized.consume()
        assert [row["x"] for row in materialized] == [row["x"] for row in rows]
    finally:
        driver.close()
    assert driver.closed
    driver.close()  # idempotent


def test_escaped_transaction_cannot_write_after_commit() -> None:
    driver = RelateDriver.connect(":memory:")
    captured: list[CypherTx] = []

    def _commit_probe(tx: CypherTx) -> None:
        captured.append(tx)
        tx.execute("CREATE (:Probe {name: 'inside'})").consume()

    try:
        driver.transact(_commit_probe)
        escaped = captured[0]
        with pytest.raises(CypherDriverError, match="no longer active"):
            escaped.execute("CREATE (:Probe {name: 'after-commit'})").consume()
        names = [
            row["name"]
            for row in driver.execute("MATCH (n:Probe) RETURN n.name AS name")
        ]
        assert names == ["inside"]
    finally:
        driver.close()


def test_escaped_transaction_cannot_write_after_rollback() -> None:
    driver = RelateDriver.connect(":memory:")
    captured: list[CypherTx] = []

    def failing(tx: CypherTx) -> None:
        captured.append(tx)
        tx.execute("CREATE (:Probe {name: 'rolled-back'})").consume()
        raise ValueError("callback failed")

    try:
        with pytest.raises(ValueError, match="callback failed"):
            driver.transact(failing)
        escaped = captured[0]
        with pytest.raises(CypherDriverError, match="no longer active"):
            escaped.execute("CREATE (:Probe {name: 'after-rollback'})").consume()
        assert list(driver.execute("MATCH (n:Probe) RETURN n.name AS name")) == []
    finally:
        driver.close()


def test_result_lifetime_keeps_materialized_rows_after_connection_close() -> None:
    driver = RelateDriver.connect(":memory:")
    result = driver.execute("UNWIND [1, 2] AS x RETURN x ORDER BY x")
    rows = list(result)
    driver.close()
    assert [row["x"] for row in rows] == [1, 2]
    assert [row["x"] for row in result] == [1, 2]


def test_relate_driver_transact_commits_and_rolls_back() -> None:
    driver = RelateDriver.connect(":memory:")

    def _commit(tx: CypherTx) -> None:
        tx.execute("CREATE (:Probe {name: 'committed'})").consume()

    try:
        driver.transact(_commit)
        names = [
            row["name"]
            for row in driver.execute("MATCH (n:Probe) RETURN n.name AS name")
        ]
        assert names == ["committed"]

        def failing(tx: CypherTx) -> None:
            tx.execute("MATCH (n:Probe) DELETE n").consume()
            tx.execute("CREATE (:Probe {name: 'replacement'})").consume()
            raise ValueError("callback failed")

        with pytest.raises(ValueError, match="callback failed"):
            driver.transact(failing)
        names = [
            row["name"]
            for row in driver.execute("MATCH (n:Probe) RETURN n.name AS name")
        ]
        assert names == ["committed"]
    finally:
        driver.close()


def test_rebuild_is_scratch_free_and_reports_stage_timings() -> None:
    lsp: dict[str, object] = {"functions": {}}
    import inspect
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        script = Path(tmp) / "lsp.json"
        script.write_text(json.dumps(lsp), encoding="utf-8")
        scripted = ScriptedLsp(script)

        def _lsp_factory() -> ScriptedLsp:
            return scripted

        view, times = pipeline.rebuild(
            FIXTURE.resolve(),
            make_index(FIXTURE.resolve()),
            _lsp_factory,
            parallel=False,
        )
    assert view is not None
    # Slice 12: every stage runs graph-native — the rebuild no longer
    # accepts any scratch driver factory or legacy bridge parameter.
    params = inspect.signature(pipeline.rebuild).parameters
    assert "scratch_driver_factory" not in params
    assert "legacy_bridge" not in params
    assert "references" in times
    assert "callshape" in times
    assert "chunks" in times
    assert "verify" in times
    assert "boundary_readback" not in times
    assert "boundary_reseed" not in times


def test_failed_verify_leaves_published_target_untouched(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    index = make_index(FIXTURE.resolve())
    scip = tmp_path / "index.scip"
    write_index(scip, index)
    lsp = tmp_path / "lsp.json"
    lsp.write_text(json.dumps({"functions": {}}), encoding="utf-8")
    target = tmp_path / "base.rl"
    target.write_bytes(b"existing snapshot")

    def failing_verify(
        self: DeriveVerify, graph: GraphView, context: StageContext
    ) -> StageResult:
        return StageResult(
            meta={
                "verify": {
                    "ok": False,
                    "imports": {"failures": 1},
                    "chunks": {"invalid": 0},
                    "typed_props": {"violations": 0},
                }
            }
        )

    monkeypatch.setattr(DeriveVerify, "run", failing_verify)
    with pytest.raises(ValueError, match="verify failed"):
        pipeline.main(
            [
                "--root",
                str(FIXTURE.resolve()),
                "--scip",
                str(scip),
                "--lsp-script",
                str(lsp),
                "--target",
                str(target),
            ],
            decoder=PyreflyScipDecoder(),
            graph_store=RelateStore(),
        )
    assert target.read_bytes() == b"existing snapshot"


def test_documented_module_commands_remain_importable() -> None:
    bench = Path(__file__).resolve().parents[1]
    for module in (
        "cerberus_bench.reflex.build",
        "cerberus_bench.reflex.evidence",
        "cerberus_bench.reflex.retrieval",
    ):
        result = subprocess.run(
            [sys.executable, "-m", module, "--help"],
            cwd=bench,
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == 0, (module, result.stderr)
