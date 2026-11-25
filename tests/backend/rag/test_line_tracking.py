"""Line numbers reported by LineTrackingTextSplitter."""

from __future__ import annotations

from adalflow.core.types import Document

from api.rag.pipeline import LineTrackingTextSplitter


def split(text: str, chunk_size: int = 350) -> list[Document]:
    splitter = LineTrackingTextSplitter(
        split_by="word", chunk_size=chunk_size, chunk_overlap=0
    )
    return splitter.call([Document(text=text, meta_data={})])


def test_trailing_newline_does_not_overshoot() -> None:
    chunks = split("alpha\nbeta\ngamma\n", chunk_size=100)

    assert len(chunks) == 1
    assert chunks[0].meta_data["start_line"] == 1
    assert chunks[0].meta_data["end_line"] == 3


def test_no_trailing_newline_is_unchanged() -> None:
    chunks = split("alpha\nbeta\ngamma", chunk_size=100)

    assert len(chunks) == 1
    assert (chunks[0].meta_data["start_line"], chunks[0].meta_data["end_line"]) == (1, 3)


def test_every_chunk_stays_inside_the_file() -> None:
    lines = [f"line {i} " + "word " * 20 for i in range(40)]
    source = "\n".join(lines) + "\n"
    chunks = split(source, chunk_size=25)

    assert len(chunks) > 1
    for chunk in chunks:
        assert chunk.meta_data["start_line"] >= 1
        assert chunk.meta_data["end_line"] <= len(lines)
