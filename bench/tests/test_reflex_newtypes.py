"""Static guards and runtime parity for Reflex primitive brands."""

from __future__ import annotations

import ast
from collections.abc import Iterator
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import assert_type

import pytest

from cerberus_bench.reflex.helpers.calls import scip_call_sites
from cerberus_bench.reflex.cypher.idents import CypherIdent, safe_cypher_ident
from cerberus_bench.reflex.helpers.sources import (
    AbsPosixPath,
    RelPosixPath,
    abs_posix,
    rel_posix,
)
from cerberus_bench.reflex.model.scip.index import (
    UTF8_CODE_UNIT_OFFSET_FROM_LINE_START,
    UTF16_CODE_UNIT_OFFSET_FROM_LINE_START,
    UTF32_CODE_UNIT_OFFSET_FROM_LINE_START,
)
from cerberus_bench.reflex.helpers.positions import AstByteCol, ScipCol, ast_col_to_scip
from support.typing_probe import check_typing


@pytest.fixture
def typing_dir() -> Iterator[Path]:
    with TemporaryDirectory(ignore_cleanup_errors=True) as directory:
        yield Path(directory)


def test_cypher_identifier_preserves_string_value() -> None:
    name = "CALLS"
    assert assert_type(safe_cypher_ident(name), CypherIdent) is name
    with pytest.raises(ValueError, match="invalid Cypher identifier"):
        safe_cypher_ident("CALLS INVALID")


def test_typed_property_check_requires_validated_identifiers(typing_dir: Path) -> None:
    check_typing(
        typing_dir,
        """
        from cerberus_bench.reflex.cypher.idents import CypherIdent, safe_cypher_ident

        def _typed_prop_violation_query(
            rel: CypherIdent, prop: CypherIdent, cypher_type: str
        ) -> str:
            return f"WHERE NOT (r.{prop} IS :: {cypher_type} NOT NULL)"

        prop = safe_cypher_ident("line_number")
        _typed_prop_violation_query(safe_cypher_ident("CALLS"), prop, "INTEGER")
        """,
        (('_typed_prop_violation_query("CALLS", prop, "INTEGER")', "bad-argument-type"),),
    )


def test_posix_paths_keep_their_string_representation(tmp_path: Path) -> None:
    path = tmp_path / "src" / "sample.py"
    assert assert_type(abs_posix(path), AbsPosixPath) == path.as_posix()
    assert assert_type(rel_posix(path, tmp_path), RelPosixPath) == "src/sample.py"


def test_path_match_requires_a_relative_posix_path(typing_dir: Path) -> None:
    check_typing(
        typing_dir,
        """
        from pathlib import Path
        from cerberus_bench.reflex.app.evidence.analyzers import path_matches
        from cerberus_bench.reflex.helpers.sources import abs_posix, rel_posix
        root = Path.cwd()
        path = root / "src.py"
        path_matches({}, rel_posix(path, root))
        """,
        (("path_matches({}, abs_posix(path))", "bad-argument-type"),),
    )


@pytest.mark.parametrize(
    ("encoding", "column"),
    [
        (UTF8_CODE_UNIT_OFFSET_FROM_LINE_START, 5),
        (UTF16_CODE_UNIT_OFFSET_FROM_LINE_START, 3),
        (UTF32_CODE_UNIT_OFFSET_FROM_LINE_START, 2),
    ],
)
def test_ast_column_converts_to_document_encoding(encoding: int, column: int) -> None:
    converted = assert_type(ast_col_to_scip("a😀.call()", AstByteCol(5), encoding), ScipCol)
    assert converted == column
    assert type(converted) is int


def test_scip_call_sites_preserve_fallback_without_source_line() -> None:
    tree = ast.parse("def run():\n    target()\n")
    assert scip_call_sites(tree, [], UTF16_CODE_UNIT_OFFSET_FROM_LINE_START) == {(2, 4)}


def test_call_ownership_keeps_ast_and_scip_columns_distinct(typing_dir: Path) -> None:
    check_typing(
        typing_dir,
        """
        import ast
        from cerberus_bench.reflex.helpers.calls import enclosing
        from cerberus_bench.reflex.helpers.positions import AstByteCol, LineNumber, ast_col_to_scip
        line = LineNumber(1)
        byte_col = AstByteCol(0)
        scip_col = ast_col_to_scip("", byte_col, 0)
        owner = enclosing(ast.parse(""), [], 0)
        owner(line, scip_col)
        """,
        (
            ("owner(line, byte_col)", "bad-argument-type"),
            ('ast_col_to_scip("", scip_col, 0)', "bad-argument-type"),
        ),
    )
