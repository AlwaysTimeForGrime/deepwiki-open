"""Live embedding and reranker transports (lazy SDK imports)."""

from __future__ import annotations

import base64
import os
from array import array
from collections.abc import Sequence
from typing import Any


class ProviderAuthError(RuntimeError):
    """Raised when a provider key is missing."""


class ProviderResponseError(RuntimeError):
    """Raised when a provider returns an unusable response."""


MAX_BATCH_TEXTS = 128
MAX_BATCH_CHARS = 200_000
MAX_CONTEXT_TOKENS = 24_000


def _batch_texts(texts: Sequence[str]) -> list[list[str]]:
    batches: list[list[str]] = []
    current: list[str] = []
    chars = 0
    for text in texts:
        if current and (
            len(current) >= MAX_BATCH_TEXTS or chars + len(text) > MAX_BATCH_CHARS
        ):
            batches.append(current)
            current = []
            chars = 0
        current.append(text)
        chars += len(text)
    if current:
        batches.append(current)
    return batches


def _split_context_group(
    group: Sequence[str], *, max_tokens: int = MAX_CONTEXT_TOKENS
) -> list[list[str]]:
    """Split a file-level group so no contextual example exceeds the model window."""
    sub_groups: list[list[str]] = []
    current: list[str] = []
    tokens = 0
    for text in group:
        estimate = max(1, len(text) // 4)
        if current and tokens + estimate > max_tokens:
            sub_groups.append(current)
            current = []
            tokens = 0
        current.append(text)
        tokens += estimate
    if current:
        sub_groups.append(current)
    return sub_groups


def _batch_groups(groups: Sequence[Sequence[str]]) -> list[list[list[str]]]:
    batches: list[list[list[str]]] = []
    current: list[list[str]] = []
    chars = 0
    for group in groups:
        size = sum(len(text) for text in group)
        if current and (
            len(current) >= MAX_BATCH_TEXTS or chars + size > MAX_BATCH_CHARS
        ):
            batches.append(current)
            current = []
            chars = 0
        current.append(list(group))
        chars += size
    if current:
        batches.append(current)
    return batches


class LiveEmbeddingProvider:
    def __init__(
        self,
        provider: str,
        model: str,
        *,
        dimensions: int | None = None,
    ) -> None:
        self.provider = provider
        self.model = model
        self.dimensions = dimensions
        self.requests = 0
        self.input_tokens = 0

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        return self._embed(texts, input_type="document")

    def embed_queries(self, texts: Sequence[str]) -> list[list[float]]:
        return self._embed(texts, input_type="query")

    def embed_document_groups(
        self, groups: Sequence[Sequence[str]]
    ) -> list[list[float]]:
        if self.provider == "pplx":
            return self._embed_pplx_groups(groups)
        if self.provider != "voyage-context":
            return self._embed(
                [text for group in groups for text in group],
                input_type="document",
            )

        self._require_key("VOYAGE_API_KEY")
        import voyageai

        client = voyageai.Client()
        vectors: list[list[float]] = []
        prepared_groups = [
            sub_group
            for group in groups
            for sub_group in _split_context_group(group)
        ]
        for batch in _batch_groups(prepared_groups):
            response = client.contextualized_embed(
                inputs=batch,
                model=self.model,
                input_type="document",
                output_dimension=self.dimensions,
            )
            self.requests += 1
            self.input_tokens += getattr(response, "total_tokens", 0) or 0
            for result in sorted(response.results, key=lambda item: item.index):
                vectors.extend(
                    [[float(value) for value in vector] for vector in result.embeddings]
                )
        return vectors

    def _embed(self, texts: Sequence[str], *, input_type: str) -> list[list[float]]:
        values = list(texts)
        if not values:
            return []
        if self.provider == "openai":
            self._require_key("OPENAI_API_KEY")
            from openai import OpenAI

            client = OpenAI()
            vectors: list[list[float]] = []
            for batch in _batch_texts(values):
                kwargs: dict[str, Any] = {"model": self.model, "input": batch}
                if self.dimensions is not None:
                    kwargs["dimensions"] = self.dimensions
                response = client.embeddings.create(**kwargs)
                self.requests += 1
                self.input_tokens += getattr(response.usage, "total_tokens", 0) or 0
                ordered = sorted(response.data, key=lambda item: item.index)
                vectors.extend(
                    [[float(value) for value in item.embedding] for item in ordered]
                )
            return vectors

        if self.provider == "voyage-context":
            self._require_key("VOYAGE_API_KEY")
            import voyageai

            client = voyageai.Client()
            vectors = []
            for batch in _batch_texts(values):
                response = client.contextualized_embed(
                    inputs=batch,
                    model=self.model,
                    input_type=input_type,
                    output_dimension=self.dimensions,
                )
                self.requests += 1
                self.input_tokens += getattr(response, "total_tokens", 0) or 0
                for result in sorted(response.results, key=lambda item: item.index):
                    vectors.extend(
                        [
                            [float(value) for value in vector]
                            for vector in result.embeddings
                        ]
                    )
            return vectors

        if self.provider == "voyage":
            self._require_key("VOYAGE_API_KEY")
            import voyageai

            client = voyageai.Client()
            vectors = []
            for batch in _batch_texts(values):
                response = client.embed(
                    batch,
                    model=self.model,
                    input_type=input_type,
                    output_dimension=self.dimensions,
                )
                self.requests += 1
                self.input_tokens += getattr(response, "total_tokens", 0) or 0
                vectors.extend(
                    [[float(value) for value in vector] for vector in response.embeddings]
                )
            return vectors

        if self.provider == "pplx":
            return self._embed_pplx(values, input_type=input_type)

        raise ProviderResponseError(f"unsupported embedding provider: {self.provider}")

    def _pplx_client(self):
        self._require_key("PERPLEXITY_API_KEY")
        from perplexity import Perplexity

        return Perplexity()

    @staticmethod
    def _decode_pplx_embedding(encoded: str) -> list[float]:
        raw = base64.b64decode(encoded)
        return [float(v) for v in array("b", raw)]

    def _embed_pplx(
        self, values: Sequence[str], *, input_type: str
    ) -> list[list[float]]:
        client = self._pplx_client()
        vectors: list[list[float]] = []
        for batch in _batch_texts(values):
            kwargs: dict[str, Any] = {
                "model": self.model,
                "input": list(batch),
                "input_type": input_type,
            }
            if self.dimensions is not None:
                kwargs["dimensions"] = self.dimensions
            response = client.embeddings.create(**kwargs)
            self.requests += 1
            self.input_tokens += int(getattr(response.usage, "total_tokens", 0) or 0)
            data = response.data or []
            for item in sorted(data, key=lambda d: d.index or 0):
                if item.embedding:
                    vectors.append(self._decode_pplx_embedding(item.embedding))
        return vectors

    def _embed_pplx_groups(self, groups: Sequence[Sequence[str]]) -> list[list[float]]:
        client = self._pplx_client()
        vectors: list[list[float]] = []
        prepared = [
            sub_group
            for group in groups
            for sub_group in _split_context_group(group)
        ]
        for batch in _batch_groups(prepared):
            response = client.embeddings.create(
                model=self.model,
                input=[list(group) for group in batch],
                input_type="document",
            )
            self.requests += 1
            self.input_tokens += int(getattr(response.usage, "total_tokens", 0) or 0)
            data = response.data or []
            for item in sorted(data, key=lambda d: d.index or 0):
                sub = item.data or []
                chunks = sorted(sub, key=lambda d: d.index or 0)
                vectors.extend(
                    self._decode_pplx_embedding(c.embedding)
                    for c in chunks
                    if c.embedding
                )
        return vectors

    @staticmethod
    def _require_key(name: str) -> None:
        if not os.environ.get(name):
            raise ProviderAuthError(f"{name} is not set.")


class LiveReranker:
    def __init__(self, model: str = "rerank-3") -> None:
        self.model = model
        self.requests = 0
        self.input_tokens = 0

    def rank(
        self, query: str, candidates: Sequence[str], *, top_k: int | None = None
    ) -> list[int]:
        if not os.environ.get("VOYAGE_API_KEY"):
            raise ProviderAuthError("VOYAGE_API_KEY is not set.")
        import voyageai

        client = voyageai.Client()
        response = client.rerank(
            query=query,
            documents=list(candidates),
            model=self.model,
            top_k=top_k,
        )
        self.requests += 1
        self.input_tokens += getattr(response, "total_tokens", 0) or 0
        return [int(result.index) for result in response.results]


def build_embedding_provider(
    provider: str,
    model: str,
    *,
    dimensions: int | None = None,
) -> LiveEmbeddingProvider:
    if provider not in {"openai", "voyage", "voyage-context", "pplx"}:
        raise ValueError(f"unsupported provider: {provider}")
    return LiveEmbeddingProvider(provider, model, dimensions=dimensions)


__all__ = [
    "LiveEmbeddingProvider",
    "LiveReranker",
    "ProviderAuthError",
    "ProviderResponseError",
    "build_embedding_provider",
]
