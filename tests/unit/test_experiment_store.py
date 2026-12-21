"""Tests for the experiment store schema and bundle validation."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

import experiment_store


def test_schema_statements_are_whole_create_tables() -> None:
    statements = experiment_store.statements()

    assert len(statements) >= 12
    assert all(statement.upper().startswith("CREATE TABLE") for statement in statements)


def test_validate_accepts_a_minimal_bundle() -> None:
    bundle = {
        "experiment": {"name": "exp", "git_commit": "abc"},
        "arm": {"name": "arm", "config": {}},
        "queries": [
            {
                "text": "where is x defined",
                "results": {"vector_rank": 1, "rerank_rank": 1},
            }
        ],
    }

    assert experiment_store.validate_bundle(bundle) == []


def test_validate_reports_missing_sections() -> None:
    errors = experiment_store.validate_bundle({"experiment": {"name": "x"}, "queries": []})

    assert "arm.name is required" in errors
    assert "queries must be a non-empty list" in errors


def test_validate_rejects_bad_judgment_labels() -> None:
    bundle = {
        "experiment": {"name": "exp"},
        "arm": {"name": "arm"},
        "queries": [
            {"text": "q", "judgments": [{"claim": "c", "label": "invented"}]}
        ],
    }

    errors = experiment_store.validate_bundle(bundle)

    assert any("label is invalid" in error for error in errors)
