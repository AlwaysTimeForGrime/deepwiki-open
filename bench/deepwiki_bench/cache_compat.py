"""Offline readers for legacy benchmark cache artifact shapes.

The readers deliberately return plain, immutable small structures and never write
or perform network I/O.  Legacy cache files are accepted at this boundary only;
callers can use the canonical mappings without knowing the historical shape.
"""

from __future__ import annotations

import json
import math
from collections.abc import Iterable, Mapping, Sequence
from numbers import Real
from pathlib import Path
from typing import Any, TypeAlias


class CacheCompatibilityError(ValueError):
    """Raised when a legacy cache artifact cannot be normalized safely."""


EmbeddingCache: TypeAlias = dict[Any, tuple[float, ...]]
RerankOrders: TypeAlias = dict[Any, tuple[Any, ...]]
DeciderScores: TypeAlias = dict[tuple[int, int], tuple[float, int]]


def _json_mapping(source: Any, *, name: str) -> Mapping[Any, Any]:
    if isinstance(source, Mapping):
        value = source
    elif isinstance(source, (str, Path)):
        path = Path(source)
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise CacheCompatibilityError(f"cannot read {name} cache artifact: {exc}") from exc
    else:
        raise CacheCompatibilityError(f"{name} cache must be a mapping or JSON path")
    if not isinstance(value, Mapping):
        raise CacheCompatibilityError(f"{name} cache root must be a JSON object")
    for wrapper in ("embeddings", "vectors", "orders", "rerank_orders", "data"):
        nested = value.get(wrapper)
        if isinstance(nested, Mapping):
            return nested
    return value


def _finite_float(value: Any, *, context: str) -> float:
    if isinstance(value, bool) or not isinstance(value, Real):
        raise CacheCompatibilityError(f"{context} must be numeric")
    number = float(value)
    if not math.isfinite(number):
        raise CacheCompatibilityError(f"{context} must be finite")
    return number


def _embedding_value(value: Any, *, identifier: Any) -> tuple[float, ...]:
    if isinstance(value, Mapping):
        for field in ("embedding", "vector", "values"):
            if field in value:
                value = value[field]
                break
    if isinstance(value, (str, bytes, Mapping)) or not isinstance(value, Sequence):
        raise CacheCompatibilityError(f"embedding cache entry {identifier!r} is not a vector")
    vector = tuple(
        _finite_float(component, context=f"embedding cache entry {identifier!r}")
        for component in value
    )
    if not vector:
        raise CacheCompatibilityError(f"embedding cache entry {identifier!r} is empty")
    return vector


def read_embedding_cache(source: Mapping[Any, Any] | str | Path) -> EmbeddingCache:
    """Normalize a legacy identifier-to-vector embedding mapping."""
    mapping = _json_mapping(source, name="embedding")
    return {identifier: _embedding_value(value, identifier=identifier) for identifier, value in mapping.items()}


def _order_value(value: Any, *, identifier: Any) -> tuple[Any, ...]:
    if isinstance(value, Mapping):
        for field in ("order", "indices", "results"):
            if field in value:
                value = value[field]
                break
    if isinstance(value, (str, bytes, Mapping)) or not isinstance(value, Sequence):
        raise CacheCompatibilityError(f"rerank order {identifier!r} is not a sequence")
    order = tuple(value)
    try:
        if len(set(order)) != len(order):
            raise CacheCompatibilityError(f"rerank order {identifier!r} contains duplicate identifiers")
    except TypeError as exc:
        raise CacheCompatibilityError(
            f"rerank order {identifier!r} contains unhashable identifiers"
        ) from exc
    return order


def read_rerank_orders(source: Mapping[Any, Any] | str | Path) -> RerankOrders:
    """Normalize legacy query-to-ranked-identifier mappings."""
    mapping = _json_mapping(source, name="rerank")
    return {identifier: _order_value(value, identifier=identifier) for identifier, value in mapping.items()}


def _jsonl_lines(source: Any) -> Iterable[str]:
    if isinstance(source, Path):
        try:
            return source.read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeError) as exc:
            raise CacheCompatibilityError(f"cannot read Decider JSONL artifact: {exc}") from exc
    if isinstance(source, str):
        path = Path(source)
        if "\n" not in source and "\r" not in source and path.exists():
            try:
                return path.read_text(encoding="utf-8").splitlines()
            except (OSError, UnicodeError) as exc:
                raise CacheCompatibilityError(f"cannot read Decider JSONL artifact: {exc}") from exc
        return source.splitlines()
    if isinstance(source, Iterable):
        return source
    raise CacheCompatibilityError("Decider JSONL source must be a path, text, or line iterable")


def read_decider_jsonl(source: Any) -> DeciderScores:
    """Read legacy ``q``/``idx``/``score``/``tokens`` rows into score mappings."""
    scores: DeciderScores = {}
    for line_number, raw_line in enumerate(_jsonl_lines(source), start=1):
        if isinstance(raw_line, bytes):
            raw_line = raw_line.decode("utf-8", errors="replace")
        if not isinstance(raw_line, str):
            raise CacheCompatibilityError(f"Decider JSONL line {line_number} is not text")
        if not raw_line.strip():
            continue
        try:
            row = json.loads(raw_line)
        except json.JSONDecodeError as exc:
            raise CacheCompatibilityError(f"Decider JSONL line {line_number} is invalid JSON: {exc.msg}") from exc
        if not isinstance(row, Mapping):
            raise CacheCompatibilityError(f"Decider JSONL line {line_number} must be an object")
        missing = [field for field in ("q", "idx", "score", "tokens") if field not in row]
        if missing:
            raise CacheCompatibilityError(
                f"Decider JSONL line {line_number} missing field(s): {', '.join(missing)}"
            )
        q, idx = row["q"], row["idx"]
        if isinstance(q, bool) or not isinstance(q, int) or q < 0:
            raise CacheCompatibilityError(f"Decider JSONL line {line_number} q must be a non-negative integer")
        if isinstance(idx, bool) or not isinstance(idx, int) or idx < 0:
            raise CacheCompatibilityError(f"Decider JSONL line {line_number} idx must be a non-negative integer")
        score = _finite_float(row["score"], context=f"Decider JSONL line {line_number} score")
        tokens = row["tokens"]
        if isinstance(tokens, bool) or not isinstance(tokens, int) or tokens < 0:
            raise CacheCompatibilityError(f"Decider JSONL line {line_number} tokens must be a non-negative integer")
        key = (q, idx)
        if key in scores:
            raise CacheCompatibilityError(f"duplicate Decider score key {key}")
        scores[key] = (score, tokens)
    return scores


# Compatibility spellings for callers migrating from script-oriented names.
load_legacy_embeddings = read_embedding_cache
load_legacy_rerank_orders = read_rerank_orders
load_decider_scores = read_decider_jsonl

__all__ = [
    "CacheCompatibilityError",
    "EmbeddingCache",
    "RerankOrders",
    "DeciderScores",
    "read_embedding_cache",
    "read_rerank_orders",
    "read_decider_jsonl",
    "load_legacy_embeddings",
    "load_legacy_rerank_orders",
    "load_decider_scores",
]
