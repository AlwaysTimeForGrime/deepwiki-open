"""Embed chunks with voyage-4-large and store the vector on the Chunk node.

Aura cannot point the GenAI plugin at Voyage (``genai.openai.baseurl`` lives in
genai.conf, self-managed only), so Voyage is written client-side. That is the
canonical embedding for this graph; the in-database OpenAI path is a comparison
arm, not the default.

Only chunks without a vector are embedded, so this is incremental: change the
context, clear ``embedding`` for the affected chunks, and re-run.

    python -m cerberus_bench.reflex.embed
"""

from __future__ import annotations

import argparse
import os

from neo4j import GraphDatabase

# pyrefly: ignore[missing-import]
from cerberus_bench.providers.live_transports import build_embedding_provider

MODEL = "voyage-4-large"
DIMS = 1024


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--property", default="embedding")
    ap.add_argument("--index", default="chunk_embeddings")
    ap.add_argument("--write", action="store_true")
    args = ap.parse_args()

    driver = GraphDatabase.driver(
        os.environ["NEO4J_URI"],
        auth=(os.environ["NEO4J_USERNAME"], os.environ["NEO4J_PASSWORD"]),
    )
    with driver.session(database="neo4j") as s:
        rows = [
            dict(r)
            # pyrefly: ignore[bad-argument-type]
            for r in s.run(f"""
            MATCH (c:Chunk)
            WHERE c.`{args.property}` IS NULL
            RETURN c.path AS path, c.chunk_index AS idx,
                   CASE WHEN c.context IS NULL OR c.context = '' THEN c.text
                        ELSE c.context + '\\n\\n' + c.text END AS payload
            ORDER BY c.path, c.chunk_index
        """)
        ]
    print("chunks", len(rows))
    if not args.write:
        print("dry run: pass --write to embed and store vectors")
        driver.close()
        return 0

    if rows:
        provider = build_embedding_provider("voyage", MODEL, dimensions=DIMS)
        vectors = list(provider.embed_documents([r["payload"] for r in rows]))
        print("vectors", len(vectors), "dims", len(vectors[0]))

        with driver.session(database="neo4j") as s:
            for i in range(0, len(rows), 200):
                batch = rows[i : i + 200]
                vecs = vectors[i : i + 200]
                s.run(
                    # pyrefly: ignore[bad-argument-type]
                    f"""
                    UNWIND $rows AS row
                    MATCH (c:Chunk {{path: row.path, chunk_index: row.idx}})
                    CALL db.create.setNodeVectorProperty(c, '{args.property}', row.embedding)
                    SET c.embedding_model = $model
                """,
                    rows=[
                        {"path": b["path"], "idx": b["idx"], "embedding": v}
                        for b, v in zip(batch, vecs)
                    ],
                    model=f"voyage/{MODEL}",
                ).consume()
                print(f"  {min(i + 200, len(rows))}/{len(rows)}", flush=True)

    with driver.session(database="neo4j") as s:
        # pyrefly: ignore[bad-argument-type]
        s.run(f"""
            CREATE VECTOR INDEX {args.index} IF NOT EXISTS
            FOR (c:Chunk) ON (c.`{args.property}`)
            OPTIONS {{indexConfig: {{`vector.dimensions`: {DIMS},
                                     `vector.similarity_function`: 'cosine'}}}}
        """).consume()
        state = s.run(
            "SHOW VECTOR INDEXES YIELD name, state WHERE name = $n RETURN state",
            n=args.index,
        ).single()
        # pyrefly: ignore[unsupported-operation]
        print(args.index, state["state"])
    driver.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
