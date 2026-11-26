"""Retrieval-backed generation diagnostic helpers."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts"))

import eval_generation  # noqa: E402


def test_module_symbols_reads_top_level_items(tmp_path):
    (tmp_path / "lib.rs").write_text(
        "pub struct Alpha;\n"
        "pub fn beta() {}\n"
        "impl Alpha { fn helper() {} }\n"
        "mod inner { fn nested() {} }\n",
        encoding="utf8",
    )

    names = {symbol["name"] for symbol in eval_generation.module_symbols(tmp_path)}

    assert names == {"Alpha", "beta"}


def test_symbol_coverage_separates_missing_context_from_bad_synthesis():
    symbols = [{"name": "Alpha"}, {"name": "beta"}, {"name": "gamma"}]

    rows = eval_generation.symbol_coverage(
        symbols, context="Alpha beta", page="Alpha"
    )

    by_name = {row["name"]: row["status"] for row in rows}
    assert by_name == {
        "Alpha": "covered",
        "beta": "bad_synthesis",
        "gamma": "missing_context",
    }


def test_symbol_matching_is_identifier_exact():
    rows = eval_generation.symbol_coverage(
        [{"name": "Foo"}], context="FooBar", page="FooBar"
    )

    assert rows[0]["in_context"] is False
    assert rows[0]["in_page"] is False
