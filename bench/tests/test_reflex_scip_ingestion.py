"""Slice 0: SCIP domain index, ingestion ports, and replay migration gates."""

from __future__ import annotations

import ast
import json
from pathlib import Path

import pytest

from cerberus_bench.reflex.helpers import calls as calls_mod
from cerberus_bench.reflex.adapters.scip.decode import PyreflyScipDecoder
from cerberus_bench.reflex.adapters.scip.pb2 import scip_pb2
from cerberus_bench.reflex.app.evaluation import (
    compare_rebuilds,
    pinned_comparison_inputs,
    portable_normalized_view,
)
from cerberus_bench.reflex.adapters.lsp import ScriptedLsp
from cerberus_bench.reflex.model.scip.index import (
    UTF16_CODE_UNIT_OFFSET_FROM_LINE_START,
    ScipDocument,
    ScipIndex,
    ScipMetadata,
    ScipOccurrence,
    ScipRelationship,
    ScipSymbolInfo,
)
from cerberus_bench.reflex import pipeline
from support.scip import decode_wire, encode_index
from test_reflex_pilot_local import FIXTURE


def _wire_index() -> scip_pb2.Index:
    index = scip_pb2.Index()
    index.metadata.project_root = "file:///original/checkout/"
    doc = index.documents.add(
        relative_path="module.py", language="python"
    )
    doc.position_encoding = UTF16_CODE_UNIT_OFFSET_FROM_LINE_START
    occ = doc.occurrences.add(
        symbol="scip-python python . . module/f().",
        symbol_roles=1,
    )
    occ.range.extend([3, 4, 5, 10, 12])
    sym = doc.symbols.add(symbol="scip-python python . . module/f().")
    rel = sym.relationships.add(
        symbol="scip-python python . . module/base#", is_implementation=True
    )
    assert rel.is_implementation
    return index


def test_decoder_preserves_domain_fields_and_encodes_roundtrip(tmp_path: Path) -> None:
    path = tmp_path / "index.scip"
    path.write_bytes(_wire_index().SerializeToString())
    rebound = tmp_path / "rebound"
    decoded = PyreflyScipDecoder().decode(path, root_rebind=rebound)
    assert isinstance(decoded, ScipIndex)
    assert decoded.metadata.project_root == rebound.resolve().as_uri()
    doc = decoded.documents[0]
    assert doc.position_encoding == UTF16_CODE_UNIT_OFFSET_FROM_LINE_START
    occ = doc.occurrences[0]
    assert isinstance(occ.range, tuple)
    assert occ.range == (3, 4, 5, 10, 12)
    assert occ.is_definition is True
    assert isinstance(doc.symbols[0].relationships[0], ScipRelationship)
    assert doc.symbols[0].relationships[0].is_implementation is True
    assert encode_index(decoded)


def test_decoder_rejects_wrong_expected_root(tmp_path: Path) -> None:
    path = tmp_path / "index.scip"
    path.write_bytes(_wire_index().SerializeToString())
    with pytest.raises(SystemExit, match="refusing to build edges"):
        PyreflyScipDecoder().decode(path, expected_root=tmp_path)


@pytest.mark.usefixtures("replay_typeshed")
def test_replayed_pinned_inputs_match_baseline_after_checkout_relocation(
    tmp_path: Path,
) -> None:
    workload = Path(__file__).parent / "fixtures" / "reflex_comparison_workload"
    relocated = tmp_path / "different" / "checkout" / FIXTURE.name
    relocated.mkdir(parents=True)
    for source in FIXTURE.glob("*.py"):
        (relocated / source.name).write_bytes(source.read_bytes())

    inputs = pinned_comparison_inputs(
        workload, relocated, tmp_path / "inputs", decoder=PyreflyScipDecoder()
    )
    assert inputs.index.metadata.project_root == relocated.resolve().as_uri()
    report = compare_rebuilds(
        inputs,
    )
    assert report["equal_content"] is True
    assert report["equal_coverage"] is True

    view, _ = pipeline.rebuild(
        relocated,
        inputs.index,
        lambda: ScriptedLsp(inputs.lsp_script),
        parallel=False,
    )
    stamped, _revision = pipeline.stamp_revision(view, relocated)
    baseline = json.loads(
        (workload / "base-graph.normalized.json").read_text(encoding="utf-8")
    )
    portable = portable_normalized_view(stamped, relocated)
    assert portable == baseline


def test_call_join_uses_document_position_encoding_for_non_ascii_columns(
    tmp_path: Path,
) -> None:
    source = (
        "def callee():\n"
        "    return 1\n"
        "\n"
        "def caller():\n"
        "    café = \"é\"; return callee()\n"
    )
    (tmp_path / "module.py").write_text(source, encoding="utf-8")
    tree = ast.parse(source)
    lines = source.splitlines()
    ast_col = next(
        col for line, col in calls_mod.call_sites(tree) if line == 5
    )
    line_text = lines[4]
    prefix = line_text.encode("utf-8")[:ast_col].decode("utf-8")
    utf16_col = len(prefix.encode("utf-16-le")) // 2
    assert utf16_col != ast_col  # non-ASCII prefix makes byte/UTF-16 columns diverge

    symbol = "scip-python python . . module/callee()."
    index = ScipIndex(
        metadata=ScipMetadata(project_root=tmp_path.as_uri()),
        documents=(
            ScipDocument(
                relative_path="module.py",
                position_encoding=UTF16_CODE_UNIT_OFFSET_FROM_LINE_START,
                occurrences=(
                    ScipOccurrence(
                        symbol=symbol,
                        symbol_roles=1,
                        range=(0, 4, 10),
                    ),
                    ScipOccurrence(
                        symbol=symbol,
                        symbol_roles=0,
                        range=(4, utf16_col, utf16_col + len("callee")),
                    ),
                ),
                symbols=(ScipSymbolInfo(symbol=symbol),),
            ),
        ),
    )

    rows, skipped = calls_mod.call_rows(index, tmp_path)
    assert skipped == 0
    assert len(rows) == 1
    assert rows[0]["caller_name"] == "caller"
    assert rows[0]["caller_line"] == 4
    assert rows[0]["call_line"] == 5
    assert rows[0]["call_col"] == utf16_col
    # Wire decode must preserve the document encoding rather than defaulting.
    decoded = decode_wire(encode_index(index))
    assert decoded.documents[0].position_encoding == UTF16_CODE_UNIT_OFFSET_FROM_LINE_START
