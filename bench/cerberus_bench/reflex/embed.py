"""Embed chunks with voyage-4-large and store the vector on the Chunk node.

Aura cannot point the GenAI plugin at Voyage (``genai.openai.baseurl`` lives in
genai.conf, self-managed only), so Voyage is written client-side. That is the
canonical embedding for this graph; the in-database OpenAI path is a comparison
arm, not the default.

Only chunks whose stored ``embed_hash`` differs from the hash of their
current payload are embedded — a chunk whose text or context changed under a
kept vector is detected and re-embedded rather than silently ranked by a
stale embedding.

    python -m cerberus_bench.reflex.embed
"""

from __future__ import annotations

import argparse
import hashlib
import os
from typing import Any

from neo4j import GraphDatabase

# pyrefly: ignore[missing-import]
from cerberus_bench.providers.live_transports import build_embedding_provider

#: Canonical embedding model used for chunk vectors.
MODEL = "voyage-4-large"

#: Dimension of the embedding space; must match the vector index config.
DIMS = 1024

#: Number of chunks written to Neo4j per UNWIND batch.
WRITE_BATCH_SIZE = 200


def main() -> int:
    """Parse args, embed un-embedded chunks, store vectors, and ensure the index.

    Returns:
        Process exit code (0 on success).
    """
    ap = argparse.ArgumentParser()
    ap.add_argument("--property", default="embedding")
    ap.add_argument("--index", default="chunk_embeddings")
    ap.add_argument("--provider", default="voyage")
    ap.add_argument("--model", default=None, help="default: voyage-4-large for voyage, required otherwise")
    ap.add_argument("--write", action="store_true")
    args = ap.parse_args()

    model = args.model or ("voyage-4-large" if args.provider == "voyage" else None)
    if model is None:
        ap.error("--model is required for non-voyage providers")

    driver = GraphDatabase.driver(
        os.environ["NEO4J_URI"],
        auth=(os.environ["NEO4J_USERNAME"], os.environ["NEO4J_PASSWORD"]),
    )
    with driver.session(database="neo4j") as s:
        chunks = [
            dict(r)
            # pyrefly: ignore[bad-argument-type]
            for r in s.run(f"""
            MATCH (c:Chunk)
            RETURN c.path AS path, c.chunk_index AS idx, c.text AS text,
                   c.`{args.property}` IS NOT NULL AS has_vec,
                   c.`{args.property}_hash` AS embed_hash,
                   CASE WHEN c.context IS NULL OR c.context = '' THEN c.text
                        ELSE c.context + '\\n\\n' + c.text END AS payload
            ORDER BY c.path, c.chunk_index
        """)
        ]
    # A vector is stale when the payload it was computed from has changed;
    # text/context writers keep the old vector, so freshness is decided by
    # hashing the payload rather than trusting its presence.
    # Contextual providers (pplx-embed-v2-context, voyage contextualized) see
    # the chunk's neighbours themselves, so they get raw text, not our
    # hand-built context prefix.
    contextual = args.provider in {"pplx", "voyage-context"}
    rows = []
    for c in chunks:
        sent = c["text"] if contextual else c["payload"]
        digest = hashlib.sha256(sent.encode("utf-8")).hexdigest()
        stored = c.get("embed_hash")
        c["embed_hash"] = digest
        c["sent"] = sent
        if not c["has_vec"] or stored != digest:
            rows.append(c)
    print("chunks", len(chunks), "to embed", len(rows))
    if not args.write:
        print("dry run: pass --write to embed and store vectors")
        driver.close()
        return 0

    if rows:
        provider = build_embedding_provider(args.provider, model, dimensions=DIMS)
        if contextual:
            # One document per file: chunks of a path in chunk_index order.
            # rows arrive sorted by (path, chunk_index), so group order and
            # flat order coincide — vectors align with rows directly.
            groups: dict[str, list[str]] = {}
            order: list[str] = []
            for r in rows:
                if r["path"] not in groups:
                    groups[r["path"]] = []
                    order.append(r["path"])
                groups[r["path"]].append(r["sent"])
            vectors = list(provider.embed_document_groups([groups[p] for p in order]))
            assert len(rows) == len(vectors), (len(rows), len(vectors))
        else:
            vectors = list(provider.embed_documents([r["sent"] for r in rows]))
        print("vectors", len(vectors), "dims", len(vectors[0]))

        with driver.session(database="neo4j") as s:
            for i in range(0, len(rows), WRITE_BATCH_SIZE):
                batch = rows[i : i + WRITE_BATCH_SIZE]
                vecs = vectors[i : i + WRITE_BATCH_SIZE]
                s.run(
                    # pyrefly: ignore[bad-argument-type]
                    f"""
                    UNWIND $rows AS row
                    MATCH (c:Chunk {{path: row.path, chunk_index: row.idx}})
                    CALL db.create.setNodeVectorProperty(c, '{args.property}', row.embedding)
                    SET c.`{args.property}_model` = $model,
                        c.`{args.property}_hash` = row.embed_hash
                """,
                    rows=[
                        {
                            "path": b["path"],
                            "idx": b["idx"],
                            "embedding": v,
                            "embed_hash": b["embed_hash"],
                        }
                        for b, v in zip(batch, vecs)
                    ],
                    model=f"{args.provider}/{model}",
                ).consume()
                print(f"  {min(i + WRITE_BATCH_SIZE, len(rows))}/{len(rows)}", flush=True)

    with driver.session(database="neo4j") as s:
        # Vector indexes must be created after the first vectors exist; the
        # IF NOT EXISTS clause makes this a no-op on subsequent runs.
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
