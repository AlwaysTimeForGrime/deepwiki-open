"""Semantic retrieval value types."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class SearchHit:
    """One ranked chunk match with exact cosine similarity."""

    path: str
    chunk_index: int
    start_line: int
    end_line: int
    text: str
    cosine_score: float

    def as_dict(self) -> dict[str, object]:
        return {
            "path": self.path,
            "chunk_index": self.chunk_index,
            "start_line": self.start_line,
            "end_line": self.end_line,
            "text": self.text,
            "cosine_score": self.cosine_score,
        }


@dataclass(frozen=True, slots=True)
class IndexMetadata:
    """Provider/model identity recorded on an indexed revision."""

    provider: str
    model: str
    dimensions: int


__all__ = ["IndexMetadata", "SearchHit"]
