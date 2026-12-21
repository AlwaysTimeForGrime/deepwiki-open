import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from cerberus_bench.models import CodeSpan, Query
from cerberus_bench.queries import QueryDataset, QueryRecord


def test_query_record_converts_legacy_shape_to_query() -> None:
    record = QueryRecord(
        query="Where is the parser configured?",
        file="src/parser.rs",
        doc_start=12,
        start=12,
        end=18,
    )

    query = record.to_query("q-1")

    assert query == Query(
        id="q-1",
        text="Where is the parser configured?",
        target=CodeSpan(file="src/parser.rs", start_line=12, end_line=18),
        origin="legacy",
    )


def test_query_record_rejects_invalid_legacy_span() -> None:
    with pytest.raises(ValidationError):
        QueryRecord(query="bad", file="src/lib.rs", doc_start=0, start=1, end=2)


def test_dataset_loads_json_and_exposes_deterministic_queries(tmp_path: Path) -> None:
    path = tmp_path / "queries.json"
    path.write_text(
        json.dumps(
            [
                {
                    "query": "Where is alpha?",
                    "file": "src/lib.rs",
                    "doc_start": 3,
                    "start": 3,
                    "end": 5,
                }
            ]
        ),
        encoding="utf-8",
    )

    dataset = QueryDataset.load(path)

    assert dataset.records[0].file == "src/lib.rs"
    assert dataset.queries == (
        Query(
            id="q-0001",
            text="Where is alpha?",
            target=CodeSpan(file="src/lib.rs", start_line=3, end_line=5),
            origin="legacy",
        ),
    )


def test_dataset_digest_is_stable_across_json_formatting(tmp_path: Path) -> None:
    records = [
        {
            "query": "Where is alpha?",
            "file": "src/lib.rs",
            "doc_start": 3,
            "start": 3,
            "end": 5,
        }
    ]
    compact = tmp_path / "compact.json"
    pretty = tmp_path / "pretty.json"
    compact.write_text(json.dumps(records, separators=(",", ":")), encoding="utf-8")
    pretty.write_text(json.dumps(records, indent=2, sort_keys=True), encoding="utf-8")

    assert QueryDataset.load(compact).digest == QueryDataset.load(pretty).digest
    assert len(QueryDataset.load(compact).digest) == 64


def test_dataset_audit_returns_matching_record_indexes_in_dataset_order() -> None:
    dataset = QueryDataset.from_records(
        [
            {"query": "Explain alpha", "file": "a.py", "doc_start": 1, "start": 1, "end": 1},
            {"query": "Explain beta", "file": "b.py", "doc_start": 2, "start": 2, "end": 3},
            {"query": "Explain alpha and beta", "file": "c.py", "doc_start": 4, "start": 4, "end": 5},
        ]
    )

    assert dataset.audit_leakage({"beta", "alpha"}) == (0, 1, 2)
    assert dataset.audit_leakage({"missing"}) == ()
