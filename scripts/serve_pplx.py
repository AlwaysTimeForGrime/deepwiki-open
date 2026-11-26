#!/usr/bin/env python
"""Serve pplx-embed-v2-context-0.6b over HTTP.

Two interfaces:

- POST /v1/contextualizedembeddings  (Voyage-compatible, grouped chunks)
- POST /v1/embeddings                (OpenAI-compatible, flat chunks)
- GET  /health

Run on the GPU box:

    set PPLX_MODEL=C:\\path\\to\\pplx-embed-v2-context-0.6b
    uv run python serve_pplx.py

Then from another machine:

    curl http://<1080ti-host>:8000/health
"""

from __future__ import annotations

import gc
import os
import threading
import time
from contextlib import asynccontextmanager
from typing import Literal

# Must be set before torch initializes the CUDA allocator.
# expandable_segments is Linux-only; max_split_size_mb is safe on Windows.
if os.name != "nt":
    os.environ.setdefault(
        "PYTORCH_CUDA_ALLOC_CONF", "expandable_segments:True,max_split_size_mb:128"
    )
else:
    os.environ.setdefault("PYTORCH_CUDA_ALLOC_CONF", "max_split_size_mb:128")

import numpy as np
import torch
import uvicorn
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
from transformers import AutoModel, AutoTokenizer

try:
    import psutil

    PROCESS = psutil.Process()
except Exception:  # psutil is optional
    PROCESS = None

MODEL_PATH = os.environ.get("PPLX_MODEL", "")
HOST = os.environ.get("PPLX_HOST", "0.0.0.0")
PORT = int(os.environ.get("PPLX_PORT", "8000"))
MAX_CHUNKS = int(os.environ.get("PPLX_MAX_CHUNKS", "12"))
MAX_TOKENS = int(os.environ.get("PPLX_MAX_TOKENS", "4608"))
MODEL_NAME = "pplx-embed-v2-context-0.6b"

model = None
tokenizer = None
lock = threading.Lock()
started_at = time.time()


def rss_gb() -> float | None:
    return round(PROCESS.memory_info().rss / 1e9, 2) if PROCESS else None


def cuda_stats() -> dict:
    return {
        "allocated_gb": round(torch.cuda.memory_allocated() / 1e9, 2),
        "reserved_gb": round(torch.cuda.memory_reserved() / 1e9, 2),
        "max_allocated_gb": round(torch.cuda.max_memory_allocated() / 1e9, 2),
        "max_reserved_gb": round(torch.cuda.max_memory_reserved() / 1e9, 2),
    }


def load_model() -> None:
    global model, tokenizer
    if not MODEL_PATH:
        raise RuntimeError("Set PPLX_MODEL to the local snapshot directory")

    print(f"loading {MODEL_PATH}", flush=True)
    try:
        model = AutoModel.from_pretrained(
            MODEL_PATH,
            trust_remote_code=True,
            dtype=torch.float16,
            attn_implementation="eager",
            device_map="cuda",
            low_cpu_mem_usage=True,
        ).eval()
    except Exception as exc:
        print(f"device_map load failed ({exc}); falling back", flush=True)
        model = (
            AutoModel.from_pretrained(
                MODEL_PATH,
                trust_remote_code=True,
                dtype=torch.float16,
                attn_implementation="eager",
                low_cpu_mem_usage=True,
            )
            .to("cuda")
            .eval()
        )
    gc.collect()
    torch.cuda.empty_cache()
    # The custom tokenizer property fails under recent Transformers versions.
    tokenizer = AutoTokenizer.from_pretrained(MODEL_PATH, padding_side="right")
    model._tokenizer = tokenizer
    print(
        f"ready on {model.device}; allocated "
        f"{torch.cuda.memory_allocated() / 1e9:.2f} GB; rss {rss_gb()} GB",
        flush=True,
    )


@asynccontextmanager
async def lifespan(app: FastAPI):
    load_model()
    yield
    torch.cuda.empty_cache()


app = FastAPI(title="pplx-embed-v2-context", lifespan=lifespan)


class ContextualRequest(BaseModel):
    inputs: list[list[str]] | list[str]
    model: str | None = None
    input_type: Literal["query", "document"] | None = None
    output_dimension: int | None = 1024


class EmbeddingsRequest(BaseModel):
    input: str | list[str]
    model: str | None = None
    dimensions: int | None = 1024


def _as_documents(inputs: list[list[str]] | list[str]) -> list[list[str]]:
    if not inputs:
        raise HTTPException(400, "inputs must not be empty")
    if isinstance(inputs[0], str):
        return [[text] for text in inputs]  # type: ignore[list-item]
    documents = inputs  # type: ignore[assignment]
    for document in documents:
        if not isinstance(document, list) or any(
            not isinstance(chunk, str) for chunk in document
        ):
            raise HTTPException(400, "each document must be a list of strings")
    return documents


def _check_dimension(dimension: int | None) -> None:
    if dimension not in (None, 1024):
        raise HTTPException(400, "this model is fixed at 1024 dimensions")


def _split_document(document: list[str]) -> list[list[str]]:
    """Split a document into consecutive parts under the chunk and token caps."""
    parts: list[list[str]] = []
    current: list[str] = []
    tokens = 0
    for chunk in document:
        size = len(tokenizer.encode(chunk, add_special_tokens=False))
        if size > MAX_TOKENS:
            raise HTTPException(
                400,
                f"single chunk is {size} tokens; limit is {MAX_TOKENS}. "
                "Split the chunk before sending.",
            )
        if current and (len(current) >= MAX_CHUNKS or tokens + size > MAX_TOKENS):
            parts.append(current)
            current, tokens = [], 0
        current.append(chunk)
        tokens += size
    if current:
        parts.append(current)
    return parts


@app.get("/health")
def health() -> dict:
    return {
        "status": "ok" if model is not None else "loading",
        "model": MODEL_NAME,
        "device": str(model.device) if model is not None else None,
        "rss_gb": rss_gb(),
        **cuda_stats(),
        "uptime_s": round(time.time() - started_at, 1),
    }


@app.get("/debug/memory")
def debug_memory() -> dict:
    return {"rss_gb": rss_gb(), **cuda_stats()}


@app.post("/v1/contextualizedembeddings")
def contextualized_embeddings(request: ContextualRequest) -> dict:
    if model is None:
        raise HTTPException(503, "model is still loading")
    _check_dimension(request.output_dimension)
    if request.input_type not in ("query", "document"):
        raise HTTPException(400, "input_type must be 'query' or 'document'")

    inputs = _as_documents(request.inputs)
    print(
        f"request type={request.input_type} docs={len(inputs)} "
        f"chunks={sum(len(document) for document in inputs)} "
        f"rss={rss_gb()} cuda={torch.cuda.memory_allocated() / 1e9:.2f}",
        flush=True,
    )

    with lock:
        torch.cuda.reset_peak_memory_stats()
        if request.input_type == "query":
            if any(len(document) != 1 for document in inputs):
                raise HTTPException(400, "each query must contain exactly one string")
            texts = [document[0] for document in inputs]
            vectors = model.encode_queries(
                [[text] for text in texts],
                normalize_embeddings=True,
                batch_size=32,
            )
            groups = [[vector[0]] for vector in vectors]
        else:
            groups = []
            for document in inputs:
                if not document:
                    raise HTTPException(400, "document chunk lists must not be empty")
                parts = _split_document(document)
                if len(parts) > 1:
                    print(
                        f"splitting {len(document)} chunks into {len(parts)} "
                        f"parts (max {MAX_CHUNKS} chunks / {MAX_TOKENS} tokens)",
                        flush=True,
                    )
                vectors = []
                for part in parts:
                    encoded = model.encode(
                        [part],
                        normalize_embeddings=True,
                        batch_size=1,
                    )[0]
                    if not np.isfinite(encoded).all():
                        raise HTTPException(500, "non-finite embedding produced")
                    vectors.append(encoded)
                groups.append(
                    np.concatenate(vectors, axis=0)
                    if len(vectors) > 1
                    else vectors[0]
                )
                torch.cuda.empty_cache()

    gc.collect()
    torch.cuda.empty_cache()
    print(
        f"done rss={rss_gb()} cuda={torch.cuda.memory_allocated() / 1e9:.2f} "
        f"peak={torch.cuda.max_memory_allocated() / 1e9:.2f} "
        f"reserved={torch.cuda.memory_reserved() / 1e9:.2f}",
        flush=True,
    )

    payload = []
    tokens = 0
    for group_index, vectors in enumerate(groups):
        rows = []
        for chunk_index, vector in enumerate(vectors):
            rows.append(
                {
                    "embedding": vector.tolist(),
                    "index": chunk_index,
                    "text": inputs[group_index][chunk_index],
                }
            )
            tokens += max(len(inputs[group_index][chunk_index]) // 4, 1)
        payload.append({"data": rows, "index": group_index})

    return {
        "data": payload,
        "model": MODEL_NAME,
        "usage": {"total_tokens": tokens},
    }


@app.post("/v1/embeddings")
def embeddings(request: EmbeddingsRequest) -> dict:
    """OpenAI-style flat embeddings. Each input is its own document context."""
    if model is None:
        raise HTTPException(503, "model is still loading")
    _check_dimension(request.dimensions)

    texts = [request.input] if isinstance(request.input, str) else request.input
    if not texts or any(not isinstance(text, str) for text in texts):
        raise HTTPException(400, "input must be a non-empty string or list of strings")

    with lock:
        groups = [
            model.encode([[text]], normalize_embeddings=True, batch_size=1)[0][0]
            for text in texts
        ]

    return {
        "object": "list",
        "data": [
            {"object": "embedding", "index": index, "embedding": vector.tolist()}
            for index, vector in enumerate(groups)
        ],
        "model": request.model or MODEL_NAME,
        "usage": {
            "prompt_tokens": sum(max(len(text) // 4, 1) for text in texts),
            "total_tokens": sum(max(len(text) // 4, 1) for text in texts),
        },
    }


if __name__ == "__main__":
    uvicorn.run(app, host=HOST, port=PORT, workers=1, log_level="info")
