"""Query-time reranker contract."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol


class Reranker(Protocol):
    """Reorder a bounded semantic candidate list by returning indices."""

    def rank(
        self, query: str, candidates: Sequence[str], *, top_k: int
    ) -> list[int]: ...


__all__ = ["Reranker"]
