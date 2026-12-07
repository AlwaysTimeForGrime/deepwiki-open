"""Indexing transformer for Voyage contextualized chunk embeddings.

`voyage-context-4` does not embed texts independently: it takes **one document's
chunks, in order**, and returns one vector per chunk that also encodes context
from the whole document. That breaks the linear `splitter -> ToEmbeddings`
pipeline, which sends flat documents one at a time.

This transformer sits where `ToEmbeddings` sits, but groups split documents by
their `file_path` first, sends each group as one document, and assigns the
returned vectors back in order.

It is not wired into `prepare_data_pipeline` by default. Turning it on in
production also requires a decision about the query embedder: queries must be
embedded with `input_type="query"`, and the voyage-4 family shares an embedding
space, so a smaller model is a legitimate choice. That decision is deliberately
left to the operator; see `docs/handoff/phase2-eval.md`.
"""

from __future__ import annotations

import os
import time
from collections import OrderedDict

from api.logger import get_logger

logger = get_logger(__name__)

CONTEXT_URL = "https://api.voyageai.com/v1/contextualizedembeddings"


def voyage_context_embed(
    texts: list[str],
    model: str = "voyage-context-4",
    output_dimension: int = 1024,
    timeout: float = 300.0,
    api_key: str | None = None,
) -> list[list[float]]:
    """Embed one document's chunks. Returns vectors in input order."""
    import requests

    key = api_key or os.environ.get("VOYAGE_API_KEY", "")
    if not key:
        raise RuntimeError("VOYAGE_API_KEY is not set")

    body = {
        "inputs": [texts],
        "model": model,
        "input_type": "document",
        "output_dimension": output_dimension,
    }
    for attempt in range(5):
        response = requests.post(
            CONTEXT_URL,
            headers={
                "Authorization": f"Bearer {key}",
                "Content-Type": "application/json",
            },
            json=body,
            timeout=timeout,
        )
        if response.status_code == 429:
            wait = response.headers.get("retry-after")
            time.sleep(float(wait) if wait else 2**attempt + 0.5)
            continue
        response.raise_for_status()
        payload = response.json()
        items = sorted(payload["data"][0]["data"], key=lambda item: item["index"])
        return [item["embedding"] for item in items]

    raise RuntimeError("Voyage contextual embedding failed after retries")


class ContextualEmbeddings:
    """Group split documents by file, embed contextually, assign vectors back.

    Args:
        embed_batch: callable taking one document's texts and returning vectors
            in the same order. Injectable for tests and for other providers.
        max_document_tokens: documents larger than this are split into
            consecutive parts because the endpoint has no truncation.
    """

    def __init__(
        self,
        embed_batch=None,
        model: str = "voyage-context-4",
        output_dimension: int = 1024,
        max_document_tokens: int = 18_000,
    ):
        self.model = model
        self.output_dimension = output_dimension
        self.max_document_tokens = max_document_tokens
        self._embed_batch = embed_batch or (
            lambda texts: voyage_context_embed(
                texts, model=model, output_dimension=output_dimension
            )
        )

    def call(self, documents: list) -> list:
        groups: "OrderedDict[str, list]" = OrderedDict()
        for position, document in enumerate(documents):
            path = (document.meta_data or {}).get(
                "file_path"
            ) or f"__document_{position}"
            groups.setdefault(path, []).append(document)

        for path, group in groups.items():
            for part in self._split(group):
                texts = [document.text or "" for document in part]
                try:
                    vectors = self._embed_batch(texts)
                except Exception as exc:
                    logger.error("Contextual embedding failed for %s: %s", path, exc)
                    raise
                if len(vectors) != len(part):
                    raise ValueError(
                        f"Embedding count mismatch for {path}: "
                        f"{len(vectors)} vectors for {len(part)} chunks"
                    )
                for document, vector in zip(part, vectors):
                    document.vector = list(vector)
                    try:
                        document.embedding = list(vector)
                    except Exception:
                        pass
        return documents

    def _split(self, group: list) -> list[list]:
        """Split an oversized document into consecutive, ordered parts."""
        parts: list[list] = []
        current: list = []
        tokens = 0
        for document in group:
            estimate = max(len(document.text or "") // 4, 1)
            if current and tokens + estimate > self.max_document_tokens:
                parts.append(current)
                current, tokens = [], 0
            current.append(document)
            tokens += estimate
        if current:
            parts.append(current)
        return parts
