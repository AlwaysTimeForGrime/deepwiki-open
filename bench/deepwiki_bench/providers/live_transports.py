"""Live provider transports.

SDK imports are lazy so offline commands and ``--help`` never require them.
The runner receives an object satisfying the embedding protocol; it never
creates SDK clients itself.
"""

from __future__ import annotations

import os
from collections.abc import Sequence


class ProviderAuthError(RuntimeError):
    """Raised when a provider key is missing."""


class ProviderResponseError(RuntimeError):
    """Raised when a provider returns an unusable response."""


MAX_BATCH_TEXTS = 128
MAX_BATCH_CHARS = 200_000


def _batch_texts(texts: Sequence[str]) -> list[list[str]]:
    batches: list[list[str]] = []
    current: list[str] = []
    chars = 0
    for text in texts:
        if current and (len(current) >= MAX_BATCH_TEXTS or chars + len(text) > MAX_BATCH_CHARS):
            batches.append(current)
            current = []
            chars = 0
        current.append(text)
        chars += len(text)
    if current:
        batches.append(current)
    return batches


def _batch_groups(groups: Sequence[Sequence[str]]) -> list[list[list[str]]]:
    batches: list[list[list[str]]] = []
    current: list[list[str]] = []
    chars = 0
    for group in groups:
        size = sum(len(text) for text in group)
        if current and (len(current) >= MAX_BATCH_TEXTS or chars + size > MAX_BATCH_CHARS):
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

    def embed_document_groups(self, groups: Sequence[Sequence[str]]) -> list[list[float]]:
        if self.provider != "voyage-context":
            return self._embed([text for group in groups for text in group], input_type="document")

        self._require_key("VOYAGE_API_KEY")
        import voyageai

        client = voyageai.Client()
        vectors: list[list[float]] = []
        for batch in _batch_groups(groups):
            response = client.contextualized_embed(
                inputs=batch,
                model=self.model,
                input_type="document",
                output_dimension=self.dimensions,
            )
            self.requests += 1
            self.input_tokens += int(getattr(response, "total_tokens", 0) or 0)
            for result in sorted(response.results, key=lambda item: item.index):
                vectors.extend([[float(value) for value in vector] for vector in result.embeddings])
        return vectors

    def _embed(self, texts: Sequence[str], *, input_type: str) -> list[list[float]]:
        values = [str(text) for text in texts]
        if not values:
            return []
        if self.provider == "openai":
            self._require_key("OPENAI_API_KEY")
            from openai import OpenAI

            client = OpenAI()
            vectors: list[list[float]] = []
            for batch in _batch_texts(values):
                kwargs = {"model": self.model, "input": batch}
                if self.dimensions is not None:
                    kwargs["dimensions"] = self.dimensions
                response = client.embeddings.create(**kwargs)
                self.requests += 1
                self.input_tokens += int(getattr(response.usage, "total_tokens", 0) or 0)
                ordered = sorted(response.data, key=lambda item: item.index)
                vectors.extend([[float(value) for value in item.embedding] for item in ordered])
            return vectors

        if self.provider in {"voyage", "voyage-context"}:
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
                self.input_tokens += int(getattr(response, "total_tokens", 0) or 0)
                vectors.extend([[float(value) for value in vector] for vector in response.embeddings])
            return vectors

        raise ProviderResponseError(f"unsupported embedding provider: {self.provider}")

    @staticmethod
    def _require_key(name: str) -> None:
        if not os.environ.get(name):
            raise ProviderAuthError(f"{name} is not set.")


class LiveGenerator:
    """OpenAI chat-completions generator with usage accounting."""

    provider = "openai"

    def __init__(self, model: str = "gpt-5.4-mini") -> None:
        self.model = model
        self.requests = 0
        self.input_tokens = 0
        self.output_tokens = 0

    def __call__(self, prompt: str) -> str:
        if not os.environ.get("OPENAI_API_KEY"):
            raise ProviderAuthError("OPENAI_API_KEY is not set.")
        from openai import OpenAI

        client = OpenAI()
        response = client.chat.completions.create(
            model=self.model,
            messages=[
                {
                    "role": "system",
                    "content": "You are a precise code documentation assistant. Cite every factual claim as file:start-end.",
                },
                {"role": "user", "content": prompt},
            ],
        )
        self.requests += 1
        usage = getattr(response, "usage", None)
        self.input_tokens += int(getattr(usage, "prompt_tokens", 0) or 0)
        self.output_tokens += int(getattr(usage, "completion_tokens", 0) or 0)
        content = response.choices[0].message.content if response.choices else None
        return str(content or "")


class LiveReranker:
    def __init__(self, model: str = "rerank-3") -> None:
        self.model = model
        self.requests = 0
        self.input_tokens = 0

    def rank(self, query: str, candidates: Sequence[str], *, top_k: int | None = None) -> list[int]:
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
        self.input_tokens += int(getattr(response, "total_tokens", 0) or 0)
        return [int(result.index) for result in response.results]


def build_embedding_provider(
    provider: str,
    model: str,
    *,
    dimensions: int | None = None,
) -> LiveEmbeddingProvider:
    if provider not in {"openai", "voyage", "voyage-context"}:
        raise ValueError(f"unsupported provider: {provider}")
    return LiveEmbeddingProvider(provider, model, dimensions=dimensions)
