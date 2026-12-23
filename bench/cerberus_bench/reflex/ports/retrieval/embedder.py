"""Embedding provider contract used by semantic indexing and search."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol


class Embedder(Protocol):
    """Provider-neutral embedding operations required by the retrieval app."""

    provider: str
    model: str

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]: ...

    def embed_document_groups(
        self, groups: Sequence[Sequence[str]]
    ) -> list[list[float]]: ...

    def embed_queries(self, texts: Sequence[str]) -> list[list[float]]: ...


__all__ = ["Embedder"]
