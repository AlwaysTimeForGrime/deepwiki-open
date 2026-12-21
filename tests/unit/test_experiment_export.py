"""Tests for artifact exporters into canonical bundles."""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

import experiment_export
import experiment_store


def write(tmp_path: Path, payload) -> Path:
    path = tmp_path / "artifact.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def test_eval30_export(tmp_path) -> None:
    artifact = write(tmp_path, [{"question": "q", "vector": 2, "rerank": 1}])

    bundle = experiment_export.export_eval30(artifact, "exp", "voyage-3", "abc")

    assert bundle["queries"][0]["results"] == {"vector_rank": 2, "rerank_rank": 1}
    assert experiment_store.validate_bundle(bundle) == []


def test_chunk_ab_selects_the_arm(tmp_path) -> None:
    artifact = write(
        tmp_path,
        [{"query": "q", "vector": 3, "v13": 2, "flash": 1, "rho": 0.8}],
    )

    bundle = experiment_export.export_chunk_ab(artifact, "exp", "flash", None)

    assert bundle["queries"][0]["results"] == {
        "vector_rank": 3,
        "rerank_rank": 1,
        "metric": 0.8,
    }
    assert experiment_store.validate_bundle(bundle) == []


def test_next_run_selects_the_arm(tmp_path) -> None:
    artifact = write(
        tmp_path,
        {"calibration": [], "rerank": [{"question": "q", "rank_a": 1, "rank_b": 2, "spearman": 0.5}]},
    )

    bundle = experiment_export.export_next_run(artifact, "exp", "b", None)

    assert bundle["queries"][0]["results"]["rerank_rank"] == 2
    assert experiment_store.validate_bundle(bundle) == []
