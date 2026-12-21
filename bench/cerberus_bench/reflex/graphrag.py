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

from neo4j import GraphDatabase
from neo4j_graphrag.embeddings.base import Embedder
from neo4j_graphrag.retrievers import HybridRetriever, VectorRetriever

# pyrefly: ignore[missing-import]
from cerberus_bench.providers.live_transports import build_embedding_provider

from .stats import bootstrap

VECTOR_INDEX = "chunk_embeddings"
FULLTEXT_INDEX = "chunk_text_fts"
DIMS = 1024
RETURN_PROPERTIES = ["path", "start_line", "end_line", "chunk_index", "relative_path"]

MODELS = {
    "genai": ("text-embedding-3-large", "openai"),
    "voyage": ("voyage-4-large", "voyage"),
}


class GenAIEmbedder(Embedder):
    """Query embedding through the in-database GenAI plugin."""

    # pyrefly: ignore[implicit-any-parameter]
    def __init__(self, driver, token: str, model: str, dimensions: int = DIMS) -> None:
        self._driver = driver
        self._token = token
        self._model = model
        self._dimensions = dimensions

    def embed_query(self, text: str) -> list[float]:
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


class VoyageEmbedder(Embedder):
    """Query embedding via Voyage, matching document vectors written client-side."""

    def __init__(self, model: str, dimensions: int = DIMS) -> None:
        self._provider = build_embedding_provider(
            "voyage", model, dimensions=dimensions
        )

    def embed_query(self, text: str) -> list[float]:
        return list(self._provider.embed_queries([text])[0])


# pyrefly: ignore[implicit-any-parameter, implicit-any-type-argument]
def _data(item) -> dict:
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
def hit(item, query: dict) -> bool:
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
    return [
        1.0 if any(hit(item, query) for item in result.items[:k]) else 0.0
        for query, result in zip(questions, results_by_query)
    ]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--questions", required=True)
    ap.add_argument("--top-k", type=int, default=30)
    ap.add_argument("--embedder", choices=sorted(MODELS), default="voyage")
    ap.add_argument(
        "--index", default=VECTOR_INDEX, help="vector index to read"
    )
    ap.add_argument("--save-hits", default=None, help="write per-question hits as JSON")
    ap.add_argument(
        "--hybrid",
        action="store_true",
        help="also run the fused full-text arm (measured harmful)",
    )
    ap.add_argument(
        "--token-env", default=None, help="defaults to OPENAI_API_KEY or VOYAGE_API_KEY"
    )
    args = ap.parse_args()

    model, provider = MODELS[args.embedder]
    index = args.index or VECTOR_INDEX
    token = os.environ[
        args.token_env
        or ("OPENAI_API_KEY" if provider == "openai" else "VOYAGE_API_KEY")
    ]
    questions = json.loads(Path(args.questions).read_text(encoding="utf-8"))
    driver = GraphDatabase.driver(
        os.environ["NEO4J_URI"],
        auth=(os.environ["NEO4J_USERNAME"], os.environ["NEO4J_PASSWORD"]),
    )
    embedder = (
        GenAIEmbedder(driver, token, model)
        if provider == "openai"
        else VoyageEmbedder(model)
    )

    # A vector index is only valid for the model that produced its vectors.
    # Two generations coexisted while the models were compared; reading an index
    # with the wrong embedder returns plausible neighbours and no error at all.
    stored, _, _ = driver.execute_query(
        "MATCH (c:Chunk) WHERE c.embedding IS NOT NULL "
        "RETURN DISTINCT c.embedding_model AS m",
        database_="neo4j",
    )
    models = sorted(r["m"] for r in stored)
    expected = f"{provider}/{model}"
    if models and models != [expected]:
        raise SystemExit(
            f"index {index} holds {models}, but --embedder {args.embedder} would "
            f"query it with {expected}. Re-embed, or pass the matching --embedder."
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

    # pyrefly: ignore[implicit-any-empty-container]
    vector_results, hybrid_results = [], []
    for i, query in enumerate(questions, 1):
        text = query["query"]
        safe = " ".join(ch if ch.isalnum() or ch.isspace() else " " for ch in text)
        vector_results.append(vector.search(query_text=text, top_k=args.top_k))
        if hybrid is not None:
            hybrid_results.append(hybrid.search(query_text=safe, top_k=args.top_k))
        if i % 25 == 0:
            print(f"  {i}/{len(questions)}", flush=True)
    driver.close()

    print(
        f"questions {len(questions)}  top_k {args.top_k}  embedder {args.embedder} {model}@{DIMS}  index {index}"
    )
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
