"""Content-addressed cache for embeddings, rerank, generation, and judgments.

Local SQLite on the hot path; can be exported to the SQL Server experiment
store later. Keys include every input that changes the output: model,
input_type, dims, and the content hash.

    from experiment_cache import get_embedding, put_embedding, key_hash
"""

from __future__ import annotations

import array
import hashlib
import json
import os
import sqlite3
import time
from pathlib import Path

DEFAULT_PATH = Path(os.environ.get("LOCALAPPDATA", ".")) / "deepwiki-cache" / "cache.sqlite"
SCHEMA = """
CREATE TABLE IF NOT EXISTS embeddings (
    key TEXT PRIMARY KEY,
    model TEXT NOT NULL,
    input_type TEXT NOT NULL,
    dims INTEGER NOT NULL,
    vector BLOB NOT NULL,
    tokens INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS scalar_cache (
    key TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    value TEXT NOT NULL,
    created_at REAL NOT NULL
);
"""


def connect(path: Path | None = None) -> sqlite3.Connection:
    target = Path(path) if path else DEFAULT_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(target, timeout=30)
    conn.executescript(SCHEMA)
    return conn


def key_hash(text: str, model: str, input_type: str, dims: int, context: str = "") -> str:
    digest = hashlib.sha256()
    digest.update(f"{model}|{input_type}|{dims}|".encode("utf-8"))
    digest.update(text.encode("utf-8"))
    if context:
        digest.update(b"|ctx|")
        digest.update(context.encode("utf-8"))
    return digest.hexdigest()


def get_embedding(
    text: str,
    model: str,
    input_type: str,
    dims: int,
    *,
    context: str = "",
    conn: sqlite3.Connection | None = None,
) -> array.array | None:
    close = conn is None
    conn = conn or connect()
    try:
        row = conn.execute(
            "SELECT vector FROM embeddings WHERE key = ?",
            (key_hash(text, model, input_type, dims, context),),
        ).fetchone()
        if not row:
            return None
        vector = array.array("f")
        vector.frombytes(row[0])
        return vector
    finally:
        if close:
            conn.close()


def put_embedding(
    text: str,
    model: str,
    input_type: str,
    dims: int,
    vector: array.array,
    tokens: int = 0,
    *,
    context: str = "",
    conn: sqlite3.Connection | None = None,
) -> None:
    close = conn is None
    conn = conn or connect()
    try:
        conn.execute(
            "INSERT OR REPLACE INTO embeddings (key, model, input_type, dims, vector, tokens, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                key_hash(text, model, input_type, dims, context),
                model,
                input_type,
                dims,
                vector.tobytes(),
                tokens,
                time.time(),
            ),
        )
        conn.commit()
    finally:
        if close:
            conn.close()


def get_scalar(kind: str, payload: dict, *, conn: sqlite3.Connection | None = None) -> dict | None:
    close = conn is None
    conn = conn or connect()
    try:
        key = hashlib.sha256(json.dumps({"kind": kind, **payload}, sort_keys=True).encode()).hexdigest()
        row = conn.execute("SELECT value FROM scalar_cache WHERE key = ?", (key,)).fetchone()
        return json.loads(row[0]) if row else None
    finally:
        if close:
            conn.close()


def _context_hash(context: str) -> str:
    return hashlib.sha256(context.encode("utf-8")).hexdigest()


def _passages_hash(passages: dict) -> str:
    return hashlib.sha256(json.dumps(passages, sort_keys=True, default=str).encode("utf-8")).hexdigest()


def get_generation(question: str, context: str, model: str, prompt: str = "") -> dict | None:
    return get_scalar(
        "generation",
        {"question": question, "context": _context_hash(context), "model": model, "prompt": prompt},
    )


def put_generation(question: str, context: str, model: str, value: dict, prompt: str = "") -> None:
    put_scalar(
        "generation",
        {"question": question, "context": _context_hash(context), "model": model, "prompt": prompt},
        value,
    )


def get_judgment(claim: str, passages: dict, model: str) -> dict | None:
    return get_scalar(
        "judgment",
        {"claim": claim, "passages": _passages_hash(passages), "model": model},
    )


def put_judgment(claim: str, passages: dict, model: str, value: dict) -> None:
    put_scalar(
        "judgment",
        {"claim": claim, "passages": _passages_hash(passages), "model": model},
        value,
    )


def put_scalar(kind: str, payload: dict, value: dict, *, conn: sqlite3.Connection | None = None) -> None:
    close = conn is None
    conn = conn or connect()
    try:
        key = hashlib.sha256(json.dumps({"kind": kind, **payload}, sort_keys=True).encode()).hexdigest()
        conn.execute(
            "INSERT OR REPLACE INTO scalar_cache (key, kind, value, created_at) VALUES (?, ?, ?, ?)",
            (key, kind, json.dumps(value), time.time()),
        )
        conn.commit()
    finally:
        if close:
            conn.close()


def prune(max_age_days: float | None = None, keep_embeddings: int | None = None) -> dict:
    """Delete stale cache rows. Returns deleted-row counts."""
    conn = connect()
    deleted = {"embeddings": 0, "scalars": 0}
    try:
        if max_age_days is not None:
            cutoff = time.time() - max_age_days * 86400
            deleted["embeddings"] += conn.execute(
                "DELETE FROM embeddings WHERE created_at < ?", (cutoff,)
            ).rowcount
            deleted["scalars"] += conn.execute(
                "DELETE FROM scalar_cache WHERE created_at < ?", (cutoff,)
            ).rowcount
        if keep_embeddings is not None:
            deleted["embeddings"] += conn.execute(
                "DELETE FROM embeddings WHERE key NOT IN ("
                "SELECT key FROM embeddings ORDER BY created_at DESC LIMIT ?)",
                (keep_embeddings,),
            ).rowcount
        conn.commit()
        return deleted
    finally:
        conn.close()


def stats() -> dict:
    conn = connect()
    try:
        embeddings = conn.execute("SELECT COUNT(*), COALESCE(SUM(tokens), 0) FROM embeddings").fetchone()
        scalars = conn.execute("SELECT COUNT(*) FROM scalar_cache").fetchone()[0]
        return {"embeddings": embeddings[0], "tokens": embeddings[1], "scalars": scalars}
    finally:
        conn.close()


if __name__ == "__main__":
    print(json.dumps(stats(), indent=1))
