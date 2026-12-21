from pathlib import Path

from cerberus_bench.corpus import discover_files, build_corpus
from cerberus_bench.chunking import FixedWindowChunker


def test_discover_files_is_sorted_and_applies_stride(tmp_path: Path) -> None:
    (tmp_path / "b.rs").write_text("b\n", encoding="utf-8")
    (tmp_path / "a.rs").write_text("a\n", encoding="utf-8")
    (tmp_path / "skip.txt").write_text("skip\n", encoding="utf-8")

    assert discover_files(tmp_path, suffixes=(".rs",), stride=1) == [
        tmp_path / "a.rs",
        tmp_path / "b.rs",
    ]
    assert discover_files(tmp_path, suffixes=(".rs",), stride=2) == [tmp_path / "a.rs"]
    assert discover_files(tmp_path, suffixes=(".rs",), max_files=1) == [
        tmp_path / "a.rs"
    ]


def test_build_corpus_loads_and_chunks_discovered_files(tmp_path: Path) -> None:
    (tmp_path / "a.rs").write_text("one\ntwo\n", encoding="utf-8")

    corpus = build_corpus(
        tmp_path,
        files=discover_files(tmp_path, suffixes=(".rs",)),
        chunker=FixedWindowChunker(lines_per_chunk=1),
    )

    assert [chunk.text for chunk in corpus.chunks] == ["one", "two"]
    assert corpus.files[0].path == "a.rs"
