from pathlib import Path

import pytest
from pydantic import ValidationError

from cerberus_bench.chunking import CastChunker, FixedWindowChunker, LineWordChunker
from cerberus_bench.models import CodeSpan, SourceFile
from cerberus_bench.source import SourceLoader, validate_citation


def test_source_file_uses_repository_relative_identity(tmp_path: Path) -> None:
    source_path = tmp_path / "src" / "lib.rs"
    source_path.parent.mkdir()
    source_path.write_text("fn alpha() {}\nfn beta() {}\n", encoding="utf-8")

    source = SourceLoader(tmp_path).load(source_path)

    assert source.path == "src/lib.rs"
    assert source.line_count == 2
    assert source.revision is None
    assert source.language == "rust"


def test_code_span_overlap_uses_inclusive_lines() -> None:
    left = CodeSpan(file="src/lib.rs", start_line=2, end_line=4)
    right = CodeSpan(file="src/lib.rs", start_line=4, end_line=7)
    other_file = CodeSpan(file="src/main.rs", start_line=2, end_line=4)

    assert left.overlaps(right)
    assert not left.overlaps(other_file)
    assert not left.overlaps(CodeSpan(file="src/lib.rs", start_line=5, end_line=8))


def test_citation_validation_rejects_unknown_files_and_out_of_range_lines(tmp_path: Path) -> None:
    source_path = tmp_path / "src" / "lib.rs"
    source_path.parent.mkdir()
    source_path.write_text("fn alpha() {}\n", encoding="utf-8")
    loader = SourceLoader(tmp_path)

    assert validate_citation(loader, "src/lib.rs", 1, 1)
    assert not validate_citation(loader, "src/missing.rs", 1, 1)
    assert not validate_citation(loader, "src/lib.rs", 1, 2)


def test_fixed_window_chunker_preserves_source_spans() -> None:
    source = SourceFile(
        path="src/lib.rs",
        text="one\ntwo\nthree\nfour\n",
        line_count=4,
        language="rust",
    )

    chunks = FixedWindowChunker(lines_per_chunk=2).chunk(source)

    assert [(chunk.start_line, chunk.end_line) for chunk in chunks] == [(1, 2), (3, 4)]
    assert [chunk.text for chunk in chunks] == ["one\ntwo", "three\nfour"]


def test_line_word_chunker_preserves_exact_spans_with_overlap() -> None:
    source = SourceFile(
        path="src/lib.rs",
        text="one two\nthree four\nfive six\n",
        line_count=3,
        language="rust",
    )

    chunks = LineWordChunker(words_per_chunk=3, overlap=1).chunk(source)

    assert [(chunk.start_line, chunk.end_line) for chunk in chunks] == [(1, 2), (2, 3), (3, 3)]
    assert chunks[0].text == "one two\nthree four"
    assert chunks[1].text == "three four\nfive six"
    assert all(chunk.budget_unit == "words" for chunk in chunks)


def test_line_word_chunker_rejects_invalid_overlap() -> None:
    with pytest.raises(ValueError, match="overlap"):
        LineWordChunker(words_per_chunk=2, overlap=2)


def test_cast_chunker_preserves_comments_attributes_and_unicode_spans() -> None:
    pytest.importorskip("tree_sitter")
    source = SourceFile(
        path="src/lib.rs",
        text="/// Build a point.\n#[derive(Debug)]\nstruct ΔPoint {\n    value: String,\n}\n",
        line_count=5,
        language="rust",
    )

    chunks = CastChunker(budget=1400).chunk(source)

    assert len(chunks) == 1
    assert chunks[0].start_line == 1
    assert chunks[0].end_line == 5
    assert "/// Build a point." in chunks[0].text
    assert "#[derive(Debug)]" in chunks[0].text
    assert "ΔPoint" in chunks[0].text


def test_domain_models_validate_at_package_boundaries() -> None:
    with pytest.raises(ValidationError):
        SourceFile(path="", text="", line_count=0, language="rust")
