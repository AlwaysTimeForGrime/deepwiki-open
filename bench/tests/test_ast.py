from __future__ import annotations

import pytest


@pytest.mark.skipif(
    pytest.importorskip("tree_sitter", reason="tree-sitter is not installed") is None,
    reason="tree-sitter is not installed",
)
def test_rust_ast_index_extracts_top_level_symbols_with_inclusive_spans() -> None:
    from cerberus_bench.ast import RustAstIndex

    source = "fn first() {}\n\nstruct Point {\n    x: i32,\n}\n"

    assert RustAstIndex(source).symbols == (
        {
            "name": "first",
            "kind": "function",
            "start_line": 1,
            "end_line": 1,
            "documentation": None,
        },
        {
            "name": "Point",
            "kind": "struct",
            "start_line": 3,
            "end_line": 5,
            "documentation": None,
        },
    )


def test_rust_ast_index_preserves_docs_order_and_decodes_replacement_bytes() -> None:
    from cerberus_bench.ast import RustAstIndex

    source = b"/// Build a point.\nstruct Point;\n\nimpl Point {}\n\xfffn ignored() {}\n"

    symbols = RustAstIndex(source).symbols

    assert symbols == (
        {
            "name": "Point",
            "kind": "struct",
            "start_line": 2,
            "end_line": 2,
            "documentation": "Build a point.",
        },
        {
            "name": "Point",
            "kind": "impl",
            "start_line": 4,
            "end_line": 4,
            "documentation": None,
        },
        {
            "name": "ignored",
            "kind": "function",
            "start_line": 5,
            "end_line": 5,
            "documentation": None,
        },
    )
    assert RustAstIndex(source).symbols == symbols
