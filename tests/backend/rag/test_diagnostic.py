"""Retrieval-backed generation diagnostic helpers."""

import sys
from pathlib import Path

import numpy as np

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


def test_module_query_names_the_module_and_files(tmp_path):
    module = tmp_path / "core" / "src"
    module.mkdir(parents=True)
    (module / "b.rs").write_text("", encoding="utf8")
    (module / "a.rs").write_text("", encoding="utf8")

    query = eval_generation.module_query(tmp_path, module)

    assert "Module: core/src" in query
    assert "- core/src/a.rs" in query
    assert query.index("a.rs") < query.index("b.rs")


def test_rank_chunks_orders_by_cosine_and_caps_candidates():
    corpus = [{"text": "a"}, {"text": "b"}, {"text": "c"}]
    vectors = np.array([[1.0, 0.0], [0.0, 1.0], [0.7, 0.7]], dtype=np.float32)

    order = eval_generation.rank_chunks(
        corpus, vectors, np.array([1.0, 0.0], dtype=np.float32), candidates=2
    )

    assert order == [0, 2]


def test_apply_rerank_keeps_configured_prefix():
    chunks = [{"text": "a"}, {"text": "b"}, {"text": "c"}]

    class Fake:
        last_call_ok = True

        def reorder(self, query, documents):
            return [2, 0, 1]

    kept, used = eval_generation.apply_rerank("q", chunks, [0, 1, 2], Fake(), keep=2)

    assert [chunk["text"] for chunk in kept] == ["c", "a"]
    assert used is True


def test_apply_rerank_falls_back_to_order_without_reranker():
    chunks = [{"text": "a"}, {"text": "b"}]

    kept, used = eval_generation.apply_rerank("q", chunks, [1, 0], None, keep=1)

    assert [chunk["text"] for chunk in kept] == ["b"]
    assert used is False


def test_apply_rerank_reports_a_failed_rerank():
    chunks = [{"text": "a"}, {"text": "b"}, {"text": "c"}]

    class Failing:
        last_call_ok = False

        def reorder(self, query, documents):
            return [2, 0, 1]

    kept, used = eval_generation.apply_rerank("q", chunks, [2, 0, 1], Failing(), keep=2)

    assert [chunk["text"] for chunk in kept] == ["c", "a"]
    assert used is False


def test_apply_rerank_survives_a_rerank_exception():
    chunks = [{"text": "a"}, {"text": "b"}]

    class Exploding:
        last_call_ok = True

        def reorder(self, query, documents):
            raise RuntimeError("boom")

    kept, used = eval_generation.apply_rerank("q", chunks, [1, 0], Exploding(), keep=1)

    assert [chunk["text"] for chunk in kept] == ["b"]
    assert used is False


def test_model_cache_suffix_keeps_default_and_separates_others():
    assert eval_generation.model_cache_suffix("voyage-context-4") == ""
    assert eval_generation.model_cache_suffix("voyage-code-4") == "-voyage-code-4"


def test_assemble_context_stops_at_the_token_budget():
    chunks = [
        {"text": "x" * 40, "file": "a.rs", "start": 1, "end": 2},
        {"text": "y" * 40, "file": "b.rs", "start": 3, "end": 4},
    ]

    context, used = eval_generation.assemble_context(chunks, budget=25)

    assert "## a.rs:1-2" in context
    assert "b.rs" not in context
    assert used <= 25


def test_build_diagnostic_corpus_uses_relative_paths(tmp_path):
    (tmp_path / "a.rs").write_text("pub fn alpha() {}\n", encoding="utf8")
    (tmp_path / "skip.txt").write_text("not rust\n", encoding="utf8")

    corpus = eval_generation.build_diagnostic_corpus(
        tmp_path, stride=1, chunk_budget=1400
    )

    assert corpus
    assert all(chunk["file"] == "a.rs" for chunk in corpus)
    assert all("text" in chunk for chunk in corpus)


def test_empty_module_has_no_symbols(tmp_path):
    assert eval_generation.module_symbols(tmp_path) == []


def test_build_diagnostic_corpus_handles_non_utf8(tmp_path):
    (tmp_path / "a.rs").write_bytes(b"pub fn alpha() {} // \xff\xfe\n")

    corpus = eval_generation.build_diagnostic_corpus(
        tmp_path, stride=1, chunk_budget=1400
    )

    assert corpus


def test_module_files_includes_parent_module_file(tmp_path):
    package = tmp_path / "thread_manager"
    package.mkdir()
    (package / "managed.rs").write_text("", encoding="utf8")
    (tmp_path / "thread_manager.rs").write_text(
        "pub struct ThreadManager;\n", encoding="utf8"
    )

    names = {path.name for path in eval_generation.module_files(package)}

    assert names == {"managed.rs", "thread_manager.rs"}


def test_module_query_includes_parent_module_file(tmp_path):
    module = tmp_path / "core" / "thread_manager"
    module.mkdir(parents=True)
    (module / "managed.rs").write_text("", encoding="utf8")
    (tmp_path / "core" / "thread_manager.rs").write_text("", encoding="utf8")

    query = eval_generation.module_query(tmp_path, module)

    assert "- core/thread_manager.rs" in query
    assert "- core/thread_manager/managed.rs" in query


def test_build_diagnostic_corpus_includes_focus_modules(tmp_path):
    (tmp_path / "a.rs").write_text("pub fn alpha() {}\n", encoding="utf8")
    module = tmp_path / "focus"
    module.mkdir()
    (module / "lib.rs").write_text("pub fn beta() {}\n", encoding="utf8")

    corpus = eval_generation.build_diagnostic_corpus(
        tmp_path, stride=10, chunk_budget=1400, focus=[module]
    )

    assert any(chunk["file"] == "focus/lib.rs" for chunk in corpus)
