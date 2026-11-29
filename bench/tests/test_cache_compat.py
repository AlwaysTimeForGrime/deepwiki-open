import json
from pathlib import Path

import pytest

from deepwiki_bench.cache_compat import (
    CacheCompatibilityError,
    read_decider_jsonl,
    read_embedding_cache,
    read_rerank_orders,
)


def test_read_embedding_cache_normalizes_legacy_mapping_without_changing_ids():
    legacy = {
        "doc:alpha": [1, 2.5],
        "doc:beta": (3.0, 4),
    }

    assert read_embedding_cache(legacy) == {
        "doc:alpha": (1.0, 2.5),
        "doc:beta": (3.0, 4.0),
    }


def test_read_rerank_orders_normalizes_legacy_mapping_without_changing_order():
    legacy = {"query:7": ["chunk:3", "chunk:1", "chunk:9"]}

    assert read_rerank_orders(legacy) == {
        "query:7": ("chunk:3", "chunk:1", "chunk:9"),
    }


def test_read_decider_jsonl_returns_canonical_score_mapping(tmp_path: Path):
    path = tmp_path / "scores.jsonl"
    path.write_text(
        "\n".join(
            [
                json.dumps({"q": 2, "idx": 9, "score": 0.75, "tokens": 31}),
                json.dumps({"q": 2, "idx": 3, "score": 0.25, "tokens": 29}),
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    assert read_decider_jsonl(path) == {
        (2, 9): (0.75, 31),
        (2, 3): (0.25, 29),
    }


@pytest.mark.parametrize(
    ("reader", "value", "message"),
    [
        (read_embedding_cache, {"doc": [1, "bad"]}, "embedding cache entry 'doc'"),
        (read_rerank_orders, {"query": [1, 1]}, "rerank order 'query'"),
    ],
)
def test_mapping_readers_reject_malformed_rows(reader, value, message):
    with pytest.raises(CacheCompatibilityError, match=message):
        reader(value)



def test_read_rerank_orders_rejects_unhashable_identifiers():
    with pytest.raises(CacheCompatibilityError, match="unhashable identifiers"):
        read_rerank_orders({"query": [["nested"]]})

def test_read_decider_jsonl_rejects_malformed_row_with_line_number():
    with pytest.raises(CacheCompatibilityError, match=r"Decider JSONL line 2.*idx"):
        read_decider_jsonl(
            [
                '{"q": 0, "idx": 1, "score": 0.5, "tokens": 4}',
                '{"q": 0, "score": 0.2, "tokens": 2}',
            ]
        )


def test_read_decider_jsonl_rejects_duplicate_stable_identifier():
    rows = [
        '{"q": 0, "idx": 1, "score": 0.5, "tokens": 4}',
        '{"q": 0, "idx": 1, "score": 0.6, "tokens": 5}',
    ]

    with pytest.raises(CacheCompatibilityError, match="duplicate Decider score key"):
        read_decider_jsonl(rows)
