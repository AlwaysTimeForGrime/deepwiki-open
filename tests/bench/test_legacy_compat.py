"""Offline compatibility checks for selected legacy benchmark contracts."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests" / "fixtures" / "legacy"


def _load_script(name: str):
    path = ROOT / "scripts" / name
    spec = importlib.util.spec_from_file_location(f"legacy_{name[:-3]}", path)
    if spec is None or spec.loader is None:
        raise AssertionError(f"could not load legacy script {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_legacy_fixture_manifest_is_explicit_and_offline():
    manifest = json.loads((FIXTURES / "manifest.json").read_text(encoding="utf-8"))

    assert manifest["schema_version"] == 1
    assert manifest["historical_config"]["network"] == "disabled"
    assert "1-based inclusive line spans" in manifest["golden_boundaries"]
    assert set(manifest["fixtures"]) == {
        "questions.json",
        "rerank-order.json",
        "decider-pointwise.jsonl",
    }


def test_legacy_retrieval_hit_semantics_use_inclusive_boundaries():
    retrieval = _load_script("eval_retrieval.py")
    questions = json.loads((FIXTURES / "questions.json").read_text(encoding="utf-8"))
    corpus = [
        {"file": "rust_boundary.rs", "start": 1, "end": 4},
        {"file": "rust_boundary.rs", "start": 5, "end": 7},
        {"file": "rust_boundary.rs", "start": 10, "end": 14},
    ]

    assert retrieval.first_hit(questions[0], [0, 2], corpus, 12, 14, "strict") == 2
    assert retrieval.first_hit(questions[1], [0, 1], corpus, 6, 7, "first_line") == 2
    assert retrieval.first_hit(questions[1], [0, 1], corpus, 5, 7, "strict") == 2

    similarities = np.asarray([[0.2, 0.1, 0.9], [0.1, 0.8, 0.2]])
    metrics = retrieval.rank_metrics(corpus, questions, similarities)
    assert metrics["strict"]["recall@1"] == 1.0
    assert metrics["first_line"]["mrr"] == 1.0


def test_legacy_cost_fixture_preserves_cached_request_accounting():
    cost = _load_script("cost.py")
    quote = cost.quote_texts(
        "perplexity",
        "pplx-decider-v1.3",
        ["one", "two"],
        cached_requests=1,
    )

    assert quote.requests == 2
    assert quote.cached_requests == 1
    assert quote.total_requests == 3
    assert quote.cost_usd > 0
    assert quote.upper_usd > quote.cost_usd
