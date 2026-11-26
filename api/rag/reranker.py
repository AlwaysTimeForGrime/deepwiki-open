"""Optional cross-encoder reranking of retrieved chunks.

Retrieval returns a candidate set; the generator only sees a prefix of it. A
reranker reorders that prefix using a model that scores query-document pairs
directly, which measurably improves precision at the cut.

Disabled by default. Enable with the ``reranker`` block in
``api/config/embedder.json`` or ``DEEPWIKI_RERANK_ENABLED=1``. If the API key is
missing or the service fails, ordering is left untouched: retrieval degrades to
its previous behaviour rather than erroring.
"""

from __future__ import annotations

import os
import time

from api.logger import get_logger

logger = get_logger(__name__)

RERANK_URL = "https://api.voyageai.com/v1/rerank"


class VoyageReranker:
    """Reorders retrieved chunks with Voyage's rerank endpoint."""

    def __init__(
        self,
        model: str = "rerank-3-lite",
        top_n: int = 8,
        candidates: int = 20,
        timeout: float = 30.0,
        api_key: str | None = None,
    ):
        self.model = model
        self.top_n = max(1, int(top_n))
        self.candidates = max(1, int(candidates))
        self.timeout = timeout
        self.api_key = api_key or os.environ.get("VOYAGE_API_KEY", "")
        self.last_call_ok = True

    @property
    def available(self) -> bool:
        return bool(self.api_key)

    def reorder(self, query: str, documents: list) -> list[int]:
        """Return indices into ``documents``, best first.

        Only the first ``candidates`` are sent; anything beyond keeps its
        original relative position after the reranked block.
        """
        count = len(documents)
        if count <= 1:
            self.last_call_ok = True
            return list(range(count))

        head = min(self.candidates, count)
        texts = [(doc.text or "")[:6000] for doc in documents[:head]]
        body = {
            "model": self.model,
            "query": query[:4000],
            "documents": texts,
            "top_k": head,
        }

        import requests

        for attempt in range(4):
            try:
                response = requests.post(
                    RERANK_URL,
                    headers={
                        "Authorization": f"Bearer {self.api_key}",
                        "Content-Type": "application/json",
                    },
                    json=body,
                    timeout=self.timeout,
                )
                if response.status_code == 429:
                    wait = response.headers.get("retry-after")
                    time.sleep(float(wait) if wait else 2**attempt + 0.5)
                    continue
                response.raise_for_status()
                payload = response.json()
                order = [
                    item["index"]
                    for item in sorted(
                        payload["data"], key=lambda item: -item["relevance_score"]
                    )
                ]
                self.last_call_ok = True
                return order + list(range(head, count))
            except Exception as exc:  # network, auth, malformed response
                logger.warning("Rerank attempt %d failed: %s", attempt + 1, exc)
                if attempt == 3:
                    break
                time.sleep(2**attempt + 0.5)

        logger.warning("Reranking unavailable, keeping retrieval order")
        self.last_call_ok = False
        return list(range(count))


def get_reranker() -> VoyageReranker | None:
    """Build a reranker from config, or return None when disabled."""
    from api.config import get_reranker_config

    config = get_reranker_config()
    if not config.get("enabled"):
        return None

    reranker = VoyageReranker(
        model=config.get("model", "rerank-3-lite"),
        top_n=config.get("top_n", 8),
        candidates=config.get("candidates", 20),
    )
    if not reranker.available:
        logger.warning(
            "Reranker enabled but VOYAGE_API_KEY is missing; retrieval order kept"
        )
        return None
    return reranker
