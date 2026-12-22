"""Live provider transports.

SDK imports are lazy so offline commands and ``--help`` never require them.
The runner receives an object satisfying the embedding protocol; it never
creates SDK clients itself.
"""

from __future__ import annotations

import base64
import os
from array import array
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal, Protocol

if TYPE_CHECKING:
    from perplexity import Perplexity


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
        if current and (len(current) >= MAX_BATCH_TEXTS or chars + len(text) > MAX_BATCH_CHARS):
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
        if self.provider == "pplx":
            return self._embed_pplx_groups(groups)
        if self.provider != "voyage-context":
            return self._embed([text for group in groups for text in group], input_type="document")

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
                    # pyrefly: ignore[bad-assignment]
                    kwargs["dimensions"] = self.dimensions
                response = client.embeddings.create(**kwargs)
                self.requests += 1
                self.input_tokens += int(getattr(response.usage, "total_tokens", 0) or 0)
                ordered = sorted(response.data, key=lambda item: item.index)
                vectors.extend([[float(value) for value in item.embedding] for item in ordered])
            return vectors

        if self.provider == "voyage-context":
            self._require_key("VOYAGE_API_KEY")
            import voyageai

            client = voyageai.Client()
            vectors: list[list[float]] = []
            for batch in _batch_texts(values):
                response = client.contextualized_embed(
                    inputs=batch,
                    model=self.model,
                    input_type=input_type,
                    output_dimension=self.dimensions,
                )
                self.requests += 1
                self.input_tokens += int(getattr(response, "total_tokens", 0) or 0)
                for result in sorted(response.results, key=lambda item: item.index):
                    vectors.extend(
                        [[float(value) for value in vector] for vector in result.embeddings]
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
                self.input_tokens += int(getattr(response, "total_tokens", 0) or 0)
                vectors.extend([[float(value) for value in vector] for vector in response.embeddings])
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
        # pplx-embed returns base64 int8 by default; cosine is scale-invariant
        # so the raw quantized values are fine as floats.
        raw = base64.b64decode(encoded)
        return [float(v) for v in array("b", raw)]

    def _embed_pplx(self, values: Sequence[str], *, input_type: str) -> list[list[float]]:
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
        # pplx-embed-v2-context takes pre-chunked documents: each inner list is
        # one document's chunks and returns one contextual embedding per chunk.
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


@dataclass(frozen=True)
class DecisionScore:
    score: float
    tokens: int = 0


class DecisionProvider(Protocol):
    """Protocol for pointwise/packed decision providers and test fakes."""

    def decide_pointwise(
        self,
        query: str,
        candidates: Sequence[str],
        *,
        prompt_template: str,
    ) -> Sequence[DecisionScore]:
        ...

    def decide_packed(
        self,
        query: str,
        groups: Sequence[Sequence[str]],
        *,
        prompt_template: str,
    ) -> Sequence[Sequence[DecisionScore]]:
        ...


class LiveDecisionProvider:
    """Transport for Perplexity Decisions or a local 1080 Ti server.

    Uses the ``perplexity`` SDK rather than raw HTTP: it keeps connections
    alive across calls, and it validates the request shape before sending.
    ``base_url`` still points at the local server when ``provider="local"``.
    """

    def __init__(
        self,
        *,
        provider: Literal["perplexity", "local"] = "perplexity",
        model: str = "pplx-decider-v1.3",
        base_url: str | None = None,
        timeout: float = 60.0,
    ) -> None:
        self.provider = provider
        self.model = model
        self.timeout = timeout
        if base_url:
            self.base_url = base_url.rstrip("/")
        elif provider == "local":
            self.base_url = os.environ.get(
                "PPLX_DECIDER_URL", "http://localhost:8000"
            ).rstrip("/")
        else:
            self.base_url = os.environ.get(
                "PERPLEXITY_API_BASE", "https://api.perplexity.ai"
            ).rstrip("/")
        self.requests = 0
        self.input_tokens = 0
        self._sdk: Perplexity | None = None

    def validate_auth(self) -> None:
        if self.provider == "perplexity" and not os.environ.get(
            "PERPLEXITY_API_KEY"
        ):
            raise ProviderAuthError("PERPLEXITY_API_KEY is not set.")

    def _client(self) -> Perplexity:
        """One SDK client per provider, so HTTP connections are reused."""
        self.validate_auth()
        if self._sdk is None:
            from perplexity import Perplexity

            self._sdk = Perplexity(
                api_key=os.environ.get("PERPLEXITY_API_KEY") or "local",
                base_url=self.base_url,
                timeout=self.timeout,
            )
        return self._sdk

    def decide_pointwise(
        self,
        query: str,
        candidates: Sequence[str],
        *,
        prompt_template: str,
    ) -> list[DecisionScore]:
        client = self._client()
        question = prompt_template.format(query=query)
        results: list[DecisionScore] = []
        for candidate in candidates:
            body = client.decisions.create(
                model=self.model,
                state=candidate,
                questions={
                    "relevant": {"type": "noul", "instructions": question}
                },
            ).model_dump()
            self.requests += 1
            usage = body.get("usage") or {}
            tokens = int(
                usage.get("input_tokens")
                or max(1, (len(candidate) + len(question)) // 4)
            )
            self.input_tokens += tokens
            results.append(
                DecisionScore(
                    score=_extract_prob(body, "relevant"),
                    tokens=tokens,
                )
            )
        return results

    def decide_packed(
        self,
        query: str,
        groups: Sequence[Sequence[str]],
        *,
        prompt_template: str,
    ) -> list[list[DecisionScore]]:
        client = self._client()
        all_groups: list[list[DecisionScore]] = []
        for group in groups:
            numbered_state = "\n\n".join(
                f"[chunk_{index + 1:02d}]\n{text}"
                for index, text in enumerate(group)
            )
            questions = {
                f"chunk_{index + 1:02d}": {
                    "type": "noul",
                    "instructions": prompt_template.format(
                        query=query,
                        chunk_id=f"chunk_{index + 1:02d}",
                    ),
                }
                for index in range(len(group))
            }
            body = client.decisions.create(
                model=self.model,
                state=numbered_state,
                questions=questions,
            ).model_dump()
            self.requests += 1
            usage = body.get("usage") or {}
            total_tokens = int(
                usage.get("input_tokens")
                or max(1, len(numbered_state) // 4)
            )
            self.input_tokens += total_tokens
            per_item_tokens = total_tokens // max(1, len(group))
            all_groups.append(
                [
                    DecisionScore(
                        score=_extract_prob(
                            body, f"chunk_{index + 1:02d}"
                        ),
                        tokens=per_item_tokens,
                    )
                    for index in range(len(group))
                ]
            )
        return all_groups


def _extract_prob(body: dict[str, Any], qid: str) -> float:
    value: Any = None
    answers = body.get("answers")
    if isinstance(answers, dict):
        item = answers.get(qid)
        if isinstance(item, dict):
            value = item.get("noul")
            if value is None:
                value = item.get("probability", item.get("score"))
    if value is None:
        decisions = body.get("decisions") or body.get("results") or []
        for item in decisions:
            if isinstance(item, dict) and item.get("id") == qid:
                value = item.get("noul")
                if value is None:
                    value = item.get("probability", item.get("score"))
                break
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ProviderResponseError(f"missing numeric score for {qid}")
    score = float(value)
    if not (0.0 <= score <= 1.0):
        raise ProviderResponseError(
            f"decision probability {score} out of range [0, 1] for {qid}"
        )
    return score


def build_embedding_provider(
    provider: str,
    model: str,
    *,
    dimensions: int | None = None,
) -> LiveEmbeddingProvider:
    if provider not in {"openai", "voyage", "voyage-context", "pplx"}:
        raise ValueError(f"unsupported provider: {provider}")
    return LiveEmbeddingProvider(provider, model, dimensions=dimensions)
