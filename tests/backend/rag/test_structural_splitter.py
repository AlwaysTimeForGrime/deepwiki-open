"""Tests for the cAST structural splitter."""

from __future__ import annotations

import pytest
from adalflow.components.data_process.text_splitter import TextSplitter
from adalflow.core.types import Document

from api.rag.structural_splitter import TreeSitterStructuralSplitter

SAMPLE = '''//! Crate level docs.

/// A thing worth documenting.
#[derive(Debug)]
pub struct Thing {
    pub x: i32,
}

impl Thing {
    /// Does a thing.
    pub fn go(&self) -> i32 {
        self.x
    }
}
'''


def split(text: str, path: str = "src/demo.rs", budget: int = 2000) -> list[Document]:
    splitter = TreeSitterStructuralSplitter(
        language="rust",
        max_chunk_size=budget,
        fallback_splitter=TextSplitter(split_by="word", chunk_size=5, chunk_overlap=0),
    )
    return splitter.call([Document(text=text, meta_data={"file_path": path})])


def nws(text: str) -> int:
    return sum(1 for ch in text if not ch.isspace())


def test_comments_and_attributes_survive() -> None:
    chunks = split(SAMPLE)
    joined = "".join(c.text for c in chunks)

    assert "/// A thing worth documenting." in joined
    assert "#[derive(Debug)]" in joined
    assert "/// Does a thing." in joined
    assert "//! Crate level docs." in joined


def test_content_is_not_lost() -> None:
    chunks = split(SAMPLE)
    joined = "".join(chunks_text(c) for c in chunks)

    # Every non-whitespace character of the source appears in some chunk.
    assert "".join(SAMPLE.split()) == "".join(joined.split())


def chunks_text(doc: Document) -> str:
    return doc.text


def test_non_ascii_source_is_not_corrupted() -> None:
    source = '// ✨ a comment with an emoji\nfn main() {\n    let s = "héllo ✓";\n}\n'
    chunks = split(source)
    joined = "".join(c.text for c in chunks)

    assert "\ufffd" not in joined  # no replacement characters from bad slicing
    assert "héllo ✓" in joined
    assert "✨" in joined


def test_oversized_node_recurses() -> None:
    methods = "\n".join(
        f"    fn method_{i}(&self) -> i32 {{ {i} }}" for i in range(40)
    )
    source = f"impl Big {{\n{methods}\n}}\n"
    chunks = split(source, budget=300)

    assert len(chunks) > 1
    for chunk in chunks:
        assert nws(chunk.text) <= 300


def test_line_numbers_are_exact() -> None:
    chunks = split(SAMPLE)
    lines = SAMPLE.splitlines()

    for chunk in chunks:
        start = chunk.meta_data["start_line"]
        end = chunk.meta_data["end_line"]
        assert 1 <= start <= end <= len(lines)
        # The first line of the chunk must be the line the metadata claims.
        first = next(ln for ln in chunk.text.splitlines() if ln.strip())
        assert lines[start - 1].strip() == first.strip()


def test_doc_comment_stays_with_the_item_it_documents() -> None:
    source = (
        "fn a() -> i32 { 1 }\n"
        "\n"
        "/// Docs for b.\n"
        "#[inline]\n"
        "fn b() -> i32 { 2 }\n"
    )
    chunks = split(source, budget=45)

    chunk_with_b = next(c for c in chunks if "fn b" in c.text)
    assert "/// Docs for b." in chunk_with_b.text
    assert "#[inline]" in chunk_with_b.text


def test_other_languages_fall_back() -> None:
    source = "import os\n\n\ndef hello():\n    return 'world'\n"
    chunks = split(source, path="src/demo.py")

    assert chunks
    assert all("start_line" in c.meta_data for c in chunks)
    assert any("def hello" in c.text for c in chunks)


def test_python_uses_the_native_grammar() -> None:
    pytest.importorskip("tree_sitter_python")

    from api.rag.structural_splitter import _get_parser

    parser = _get_parser("python")
    tree = parser.parse(b"def hello():\n    return 1\n")

    assert tree.root_node.type == "module"


def test_python_chunks_preserve_content() -> None:
    pytest.importorskip("tree_sitter_python")
    source = (
        "def outer(x):\n"
        "    def inner(y):\n"
        "        return y\n"
        "    return inner(x)\n"
        "\n"
        "class Thing:\n"
        "    def go(self):\n"
        "        return 1\n"
    )
    splitter = TreeSitterStructuralSplitter(
        language="python",
        max_chunk_size=2000,
        fallback_splitter=TextSplitter(split_by="word", chunk_size=5, chunk_overlap=0),
    )

    chunks = splitter.call([Document(text=source, meta_data={"file_path": "demo.py"})])
    joined = "".join(chunk.text for chunk in chunks)

    assert "".join(source.split()) == "".join(joined.split())
    assert any("class Thing" in chunk.text for chunk in chunks)
