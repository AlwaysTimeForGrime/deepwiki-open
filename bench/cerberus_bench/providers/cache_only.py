"""Provider adapters that deliberately cannot perform network I/O."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

# pyrefly: ignore[missing-import]
from cerberus_bench.cache import CacheKey, DiskCacheArtifactStore

from .base import EmbeddingBatch, RankingOrder


class OfflineCacheMiss(KeyError):
    """Raised when an offline provider cannot find a requested artifact."""


ArtifactSource = Mapping[Any, Any] | DiskCacheArtifactStore


def _vector(value: Any, *, text: str) -> tuple[float, ...]:
    try:
        return tuple(float(component) for component in value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"cached embedding for {text!r} is not a numeric vector") from exc


class CacheOnlyEmbeddingProvider:
    """Read embeddings from a mapping or a versioned disk-cache artifact."""

    def __init__(
        self,
        artifacts: ArtifactSource,
        *,
        key: CacheKey | None = None,
        document_key: CacheKey | None = None,
        query_key: CacheKey | None = None,
    ) -> None:
        self._artifacts = artifacts
        self._key = key
        self._document_key = document_key
        self._query_key = query_key

    def embed_documents(self, texts: Sequence[str]) -> EmbeddingBatch:
        return self._embed(texts, input_type="documents", key=self._document_key or self._key)

    def embed_queries(self, texts: Sequence[str]) -> EmbeddingBatch:
        return self._embed(texts, input_type="queries", key=self._query_key or self._key)

    def _embed(
        self, texts: Sequence[str], *, input_type: str, key: CacheKey | None
    ) -> tuple[tuple[float, ...], ...]:
        cached = self._load_artifact(key)
        vectors: list[tuple[float, ...]] = []
        for text in texts:
            value = self._lookup(cached, text, input_type=input_type)
            if value is _MISSING:
                raise OfflineCacheMiss(
                    f"embedding cache miss for {input_type} text {text!r}"
                )
            vectors.append(_vector(value, text=text))
        return tuple(vectors)

    def _load_artifact(self, key: CacheKey | None) -> Any:
        if not isinstance(self._artifacts, DiskCacheArtifactStore):
            return self._artifacts
        if key is not None:
            return self._artifacts.get_json(key)
        return None

    def _lookup(self, cached: Any, text: str, *, input_type: str) -> Any:
        if isinstance(self._artifacts, DiskCacheArtifactStore) and self._key is None:
            per_text_key = CacheKey(
                kind="embeddings", payload={"input_type": input_type, "text": text}
            )
            return self._artifacts.get_json(per_text_key)
        if isinstance(cached, Mapping):
            return cached.get(text, _MISSING)
        return _MISSING


class CacheOnlyReranker:
    """Read candidate orders from a mapping or a versioned disk-cache artifact."""

    def __init__(self, artifacts: ArtifactSource, *, key: CacheKey | None = None) -> None:
        self._artifacts = artifacts
        self._key = key

    def rank(self, query: str, candidates: Sequence[str]) -> RankingOrder:
        cached = self._load_artifact()
        value = self._lookup(cached, query, candidates)
        if value is _MISSING:
            raise OfflineCacheMiss(f"rerank cache miss: missing cached order for query {query!r}")
        return tuple(value)

    def rerank(self, query: str, candidates: Sequence[str]) -> RankingOrder:
        """Compatibility spelling for callers that use ``rerank``."""
        return self.rank(query, candidates)

    def _load_artifact(self) -> Any:
        if isinstance(self._artifacts, DiskCacheArtifactStore):
            return self._artifacts.get_json(self._key) if self._key is not None else None
        return self._artifacts

    @staticmethod
    def _lookup(cached: Any, query: str, candidates: Sequence[str]) -> Any:
        if not isinstance(cached, Mapping):
            return _MISSING
        exact = (query, tuple(candidates))
        if exact in cached:
            return cached[exact]
        return cached.get(query, _MISSING)


_MISSING = object()
