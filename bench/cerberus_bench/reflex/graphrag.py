"""GraphRAG retrievers over the graph.

Two embedding paths, because Aura can only reach one of them:

- ``genai``  the Neo4j GenAI plugin, in-database (``ai.text.embed``). Providers
  are OpenAI, Azure OpenAI, Vertex AI and Bedrock Titan; the base URL is fixed
  by ``genai.conf``, which Aura does not expose. Default here.
- ``voyage`` the Voyage SDK, client-side. Kept because the corpus was first
  embedded with it and the comparison needs both arms on the same chunks.

Documents and queries must use the same model, so ``--embedder`` also selects
which ``Chunk.embedding`` generation is valid.

    python -m cerberus_bench.reflex.graphrag --questions q.json --embedder genai
"""

from __future__ import annotations

import argparse
import ast
import json
import os
from pathlib import Path

from neo4j import Driver, GraphDatabase
from neo4j_graphrag.embeddings.base import Embedder
from neo4j_graphrag.retrievers import HybridRetriever, VectorRetriever

# pyrefly: ignore[missing-import]
from cerberus_bench.providers.live_transports import (
    LiveReranker,
    build_embedding_provider,
)

from .stats import bootstrap

VECTOR_INDEX = "chunk_embeddings"
FULLTEXT_INDEX = "chunk_text_fts"
DIMS = 1024
RETURN_PROPERTIES = [
    "path", "start_line", "end_line", "chunk_index", "relative_path",
    "text", "context",
]

MODELS = {
    "genai": ("text-embedding-3-large", "openai", "embedding"),
    "voyage": ("voyage-4-large", "voyage", "embedding"),
    "pplx": ("pplx-embed-v2-context-0.6b", "pplx", "pplx_embedding"),
}


class GenAIEmbedder(Embedder):
    """Query embedding through the in-database GenAI plugin."""

    def __init__(self, driver: Driver, token: str, model: str, dimensions: int = DIMS) -> None:
        """Initialize the GenAI-backed embedder.

        Args:
            driver: Neo4j driver used to execute the ``ai.text.embed`` query.
            token: API token passed through to the GenAI plugin (e.g. OpenAI key).
            model: Model name resolved by the GenAI plugin's provider configuration.
            dimensions: Number of output dimensions requested for the embedding.
        """
        self._driver = driver
        self._token = token
        self._model = model
        self._dimensions = dimensions

    def embed_query(self, text: str) -> list[float]:
        """Embed a single query string via the in-database GenAI plugin.

        Args:
            text: The query text to embed.

        Returns:
            The embedding vector as a list of floats.
        """
        records, _, _ = self._driver.execute_query(
            """
            RETURN toFloatList(ai.text.embed($text, 'openai',
            {token: $token, model: $model, vendorOptions: {dimensions: $dims}})) AS v
            """,
            text=text,
            token=self._token,
            model=self._model,
            dims=self._dimensions,
            database_="neo4j",
        )
        return list(records[0]["v"])


class ProviderEmbedder(Embedder):
    """Query embedding via a client-side provider (voyage, pplx, ...)."""

    def __init__(self, provider: str, model: str, dimensions: int = DIMS) -> None:
        """Initialize the provider-backed embedder.

        Args:
            provider: Provider name passed to ``build_embedding_provider``.
            model: Model name (e.g. ``voyage-4-large``, ``pplx-embed-v2-context-0.6b``).
            dimensions: Number of output dimensions requested for the embedding.
        """
        self._provider = build_embedding_provider(
            provider, model, dimensions=dimensions
        )

    def embed_query(self, text: str) -> list[float]:
        """Embed a single query string via the provider SDK.

        Args:
            text: The query text to embed.

        Returns:
            The embedding vector as a list of floats.
        """
        return list(self._provider.embed_queries([text])[0])


# pyrefly: ignore[implicit-any-parameter, implicit-any-type-argument]
def _data(item) -> dict:
    """Extract a metadata dictionary from a retrieved chunk item.

    Handles content stored as a dict, a stringified dict literal, or plain
    metadata, normalizing all cases to a single dict.

    Args:
        item: A retrieved result item with ``content`` and ``metadata`` attributes.

    Returns:
        The chunk metadata as a dict, or an empty dict if none is available.
    """
    content = item.content
    if isinstance(content, dict):
        return content
    if isinstance(content, str):
        try:
            # pyrefly: ignore[missing-attribute]
            parsed = ast.literal_eval(content)
            if isinstance(parsed, dict):
                return parsed
        except (ValueError, SyntaxError):
            pass
    return item.metadata or {}


# pyrefly: ignore[implicit-any-parameter, implicit-any-type-argument]
def _candidate_text(data: dict) -> str:
    """Build the reranker document from chunk metadata: context prefix plus text."""
    text = str(data.get("text") or "")
    context = str(data.get("context") or "")
    return f"{context}\n\n{text}" if context else text


# pyrefly: ignore[implicit-any-parameter, implicit-any-type-argument]
def hit(item, query: dict) -> bool:
    """Determine whether a retrieved item matches the gold span of a query.

    A hit requires the item's file path to match the query file (anchored on a
    path separator so ``b.py`` cannot match ``.../ab.py``) and its line range
    to overlap the query's line range.

    Args:
        item: A retrieved result item with ``content``/``metadata`` attributes.
        query: A question dict with ``file``, ``start``, and ``end`` keys.

    Returns:
        ``True`` if the item overlaps the gold span in the same file.
    """
    data = _data(item)
    path = str(data.get("path", "")).replace("\\", "/")
    start = data.get("start_line")
    end = data.get("end_line")
    if start is None or end is None:
        return False
    # Anchor on a path separator: a bare endswith lets "b.py" match ".../ab.py".
    want = "/" + query["file"].replace("\\", "/")
    return (
        (path == want[1:] or path.endswith(want))
        and start <= query["end"]
        and query["start"] <= end
    )


# pyrefly: ignore[implicit-any-parameter]
def hits_at(results_by_query, questions, k: int) -> list[float]:
    """Compute per-question recall@k indicators.

    Args:
        results_by_query: List of retrieval results, aligned 1:1 with questions.
        questions: List of question dicts with gold ``file``/``start``/``end`` spans.
        k: Number of top-ranked results to consider per question.

    Returns:
        A list of 1.0/0.0 floats, one per question, indicating a hit within top-k.
    """
    return [
        1.0 if any(hit(item, query) for item in result.items[:k]) else 0.0
        for query, result in zip(questions, results_by_query)
    ]


def main() -> int:
    """Run the GraphRAG retrieval benchmark over a set of questions.

    Loads questions from JSON, verifies the stored chunk embeddings match the
    selected embedder, runs vector (and optionally hybrid) retrieval, and
    reports recall at k=1, 5, 10 with an optional paired bootstrap comparison.

    Returns:
        Process exit code (0 on success).
    """
    ap = argparse.ArgumentParser()
    ap.add_argument("--questions", required=True)
    ap.add_argument("--top-k", type=int, default=30)
    ap.add_argument("--embedder", choices=sorted(MODELS), default="voyage")
    ap.add_argument("--index", default=VECTOR_INDEX, help="vector index to read")
    ap.add_argument("--save-hits", default=None, help="write per-question hits as JSON")
    ap.add_argument(
        "--rerank",
        default=None,
        metavar="MODEL",
        help="rerank the vector top-k with this Voyage reranker model",
    )
    ap.add_argument(
        "--hybrid",
        action="store_true",
        help="also run the fused full-text arm (measured harmful)",
    )
    ap.add_argument(
        "--token-env", default=None, help="defaults to OPENAI_API_KEY or VOYAGE_API_KEY"
    )
    args = ap.parse_args()

    model, provider, prop = MODELS[args.embedder]
    index = args.index or VECTOR_INDEX
    questions = json.loads(Path(args.questions).read_text(encoding="utf-8"))
    driver = GraphDatabase.driver(
        os.environ["NEO4J_URI"],
        auth=(os.environ["NEO4J_USERNAME"], os.environ["NEO4J_PASSWORD"]),
    )
    indexes, _, _ = driver.execute_query(
        "SHOW VECTOR INDEXES YIELD name, labelsOrTypes, properties "
        "WHERE name = $index RETURN labelsOrTypes, properties",
        index=index,
        database_="neo4j",
    )
    if not any(row["labelsOrTypes"] == ["Chunk"] and row["properties"] == [prop] for row in indexes):
        driver.close()
        raise SystemExit(f"index {index} must index Chunk.{prop} for --embedder {args.embedder}")

    # A vector index is only valid for the model that produced its vectors.
    # Two generations coexisted while the models were compared; reading an index
    # with the wrong embedder returns plausible neighbours and no error at all.
    stored, _, _ = driver.execute_query(
        f"MATCH (c:Chunk) WHERE c.{prop} IS NOT NULL "
        f"RETURN DISTINCT c.{prop}_model AS m",
        database_="neo4j",
    )
    models = sorted((r["m"] for r in stored), key=str)
    expected = f"{provider}/{model}"
    if models and models != [expected]:
        driver.close()
        raise SystemExit(
            f"index {index} holds {models}, but --embedder {args.embedder} would "
            f"query it with {expected}. Re-embed, or pass the matching --embedder."
        )

    embedder = (
        GenAIEmbedder(driver, os.environ[args.token_env or "OPENAI_API_KEY"], model)
        if provider == "openai"
        else ProviderEmbedder(provider, model)
    )
    vector = VectorRetriever(
        driver, index, embedder=embedder, return_properties=RETURN_PROPERTIES
    )
    hybrid = (
        HybridRetriever(
            driver,
            index,
            FULLTEXT_INDEX,
            embedder=embedder,
            return_properties=RETURN_PROPERTIES,
        )
        if args.hybrid
        else None
    )

    reranker = LiveReranker(model=args.rerank) if args.rerank else None

    # pyrefly: ignore[implicit-any-empty-container]
    vector_results, hybrid_results, rerank_results = [], [], []
    for i, query in enumerate(questions, 1):
        text = query["query"]
        safe = " ".join(ch if ch.isalnum() or ch.isspace() else " " for ch in text)
        result = vector.search(query_text=text, top_k=args.top_k)
        vector_results.append(result)
        if hybrid is not None:
            hybrid_results.append(hybrid.search(query_text=safe, top_k=args.top_k))
        if reranker is not None:
            items = list(result.items[: args.top_k])
            docs = [_candidate_text(_data(item)) for item in items]
            order = reranker.rank(query=text, candidates=docs, top_k=len(docs))
            rerank_results.append([items[j] for j in order])
        if i % 25 == 0:
            print(f"  {i}/{len(questions)}", flush=True)
    driver.close()

    print(
        f"questions {len(questions)}  top_k {args.top_k}  embedder {args.embedder} {model}@{DIMS}  index {index}"
        + (f"  rerank {args.rerank}" if args.rerank else "")
    )
    if reranker is not None:
        for k in (1, 5, 10):
            r = sum(
                1.0
                if any(hit(item, query) for item in items[:k])
                else 0.0
                for query, items in zip(questions, rerank_results)
            ) / len(questions)
            print(f"  r@{k:<2}  reranked {r:.3f}")
    if hybrid is None:
        for k in (1, 5, 10):
            v = sum(hits_at(vector_results, questions, k)) / len(questions)
            print(f"  r@{k:<2}  vector {v:.3f}")
    else:
        for k in (1, 5, 10):
            v = sum(hits_at(vector_results, questions, k)) / len(questions)
            h = sum(hits_at(hybrid_results, questions, k)) / len(questions)
            print(f"  r@{k:<2}  vector {v:.3f}   hybrid {h:.3f}")
    if args.save_hits:
        Path(args.save_hits).write_text(
            json.dumps(
                {
                    f"vector@{k}": hits_at(vector_results, questions, k)
                    for k in (1, 5, 10)
                }
            ),
            encoding="utf-8",
        )

    for k in (1, 5):
        if hybrid is None:
            break
        diffs = [
            b - a
            for a, b in zip(
                hits_at(vector_results, questions, k),
                hits_at(hybrid_results, questions, k),
            )
        ]
        lo, hi, p = bootstrap(diffs)
        print(
            f"  paired k={k}: delta {sum(diffs) / len(diffs):+.3f} "
            f"CI [{lo:+.3f}, {hi:+.3f}] p={p:.3f}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
