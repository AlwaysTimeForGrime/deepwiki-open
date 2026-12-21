"""Contextual embedding transformer: grouping, ordering, splitting."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from api.rag.contextual_embeddings import ContextualEmbeddings


def chunk(text: str, path: str | None = None) -> SimpleNamespace:
    return SimpleNamespace(
        text=text,
        meta_data={"file_path": path} if path else {},
        vector=None,
        embedding=None,
    )


class Recorder:
    def __init__(self, dimensions: int = 2) -> None:
        self.calls: list[list[str]] = []
        self.dimensions = dimensions

    def __call__(self, texts: list[str]) -> list[list[float]]:
        self.calls.append(list(texts))
        # vector encodes the text length and its position within the call
        return [[float(len(text)), float(index)] for index, text in enumerate(texts)]


def test_groups_by_file_and_preserves_order() -> None:
    recorder = Recorder()
    documents = [chunk("aa", "a.rs"), chunk("bb", "a.rs"), chunk("ccc", "b.rs")]

    ContextualEmbeddings(embed_batch=recorder).call(documents)

    assert recorder.calls == [["aa", "bb"], ["ccc"]]
    assert documents[0].vector == [2.0, 0.0]
    assert documents[1].vector == [2.0, 1.0]
    assert documents[2].vector == [3.0, 0.0]


def test_documents_without_path_are_embedded_separately() -> None:
    recorder = Recorder()
    documents = [chunk("aa"), chunk("bbb")]

    ContextualEmbeddings(embed_batch=recorder).call(documents)

    assert recorder.calls == [["aa"], ["bbb"]]


def test_oversized_document_is_split_into_ordered_parts() -> None:
    recorder = Recorder()
    documents = [chunk("x" * 40, "a.rs"), chunk("y" * 40, "a.rs"), chunk("z" * 40, "a.rs")]

    ContextualEmbeddings(embed_batch=recorder, max_document_tokens=12).call(documents)

    assert len(recorder.calls) == 3
    assert all(len(call) == 1 for call in recorder.calls)
    assert [d.vector[0] for d in documents] == [40.0, 40.0, 40.0]


def test_vector_count_mismatch_is_an_error() -> None:
    def wrong(texts: list[str]) -> list[list[float]]:
        return [[0.0]]  # one vector for two chunks

    with pytest.raises(ValueError):
        ContextualEmbeddings(embed_batch=wrong).call(
            [chunk("aa", "a.rs"), chunk("bb", "a.rs")]
        )
