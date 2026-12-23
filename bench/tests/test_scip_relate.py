"""Tests for cerberus_bench.scip_relate — SCIP -> Cypher extraction."""

from __future__ import annotations

from pathlib import Path

from cerberus_bench.scip_relate import build_graph, load_indexes, project_root, q
from cerberus_bench.reflex.adapters.scip.decode import PyreflyScipDecoder
from cerberus_bench.reflex.model.scip.index import (
    ScipDocument,
    ScipIndex,
    ScipMetadata,
)

INFERENCE_SCIP = Path(__file__).resolve().parents[2] / "inference" / "index.scip"


def _index_with_root(root: str) -> ScipIndex:
    return ScipIndex(
        metadata=ScipMetadata(project_root=root),
        documents=(ScipDocument(relative_path="x.py"),),
    )


def test_q_escapes_strings() -> None:
    assert q("it's") == "'it''s'"
    assert q(3) == "3"
    assert q(None) == "null"
    assert q(True) == "true"


def test_project_root_local_uri() -> None:
    index = _index_with_root("file:///C:/Projects/Cerberus/inference/")
    assert project_root(index).as_posix().endswith("Cerberus/inference")


def test_build_graph_inference_index() -> None:
    index = PyreflyScipDecoder().decode(INFERENCE_SCIP)
    script, stats = build_graph([(INFERENCE_SCIP, index)])

    assert stats["repos"] == 1
    assert stats["files"] == 2
    assert stats["symbols"] > 0
    assert stats["symbol_defs"] == stats["symbols"]
    assert "MERGE (r:Repository" in script
    assert "MERGE (f:File" in script
    assert ":CONTAINS]->(n)" in script
    # FILE_REFERENCES is File-scoped (reflex's REFERENCES is Function-scoped);
    # the source endpoint must be a File node.
    assert ":FILE_REFERENCES" in script or stats["references"] == 0
    assert "(f:File {path: row.src})" in script or stats["references"] == 0
    assert ":IMPORTS" in script or stats["imports"] == 0
    # every emitted statement is terminated before the next begins
    assert "';\n'" not in script


def test_load_indexes_parses() -> None:
    indexes = load_indexes([INFERENCE_SCIP])
    assert len(indexes) == 1
    assert len(indexes[0][1].documents) == 2
