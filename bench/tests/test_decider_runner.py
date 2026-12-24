"""Tests for DeciderRunner pointwise and packed scoring modes."""

from __future__ import annotations

from collections.abc import Sequence
import json
from pathlib import Path
from typing import cast

import pytest

from cerberus_bench.models import Chunk, CodeSpan, Query, RankedResult
from cerberus_bench.providers.live_transports import DecisionScore
from cerberus_bench.runners.decider import (
    DEFAULT_PACKED_PROMPT,
    DEFAULT_POINTWISE_PROMPT,
    DeciderRunner,
    ScoringMode,
    prompt_digest,
)


class _DeterministicDecisionProvider:
    def __init__(self, scores_by_text: dict[str, tuple[float, int]]) -> None:
        self.scores_by_text = scores_by_text
        self.pointwise_calls: list[tuple[str, list[str], str]] = []
        self.packed_calls: list[tuple[str, list[list[str]], str]] = []

    def decide_pointwise(
        self,
        query: str,
        candidates: Sequence[str],
        *,
        prompt_template: str,
    ) -> list[DecisionScore]:
        items = list(candidates)
        self.pointwise_calls.append((query, items, prompt_template))
        return [
            DecisionScore(
                score=self.scores_by_text[text][0],
                tokens=self.scores_by_text[text][1],
            )
            for text in items
        ]

    def decide_packed(
        self,
        query: str,
        groups: Sequence[Sequence[str]],
        *,
        prompt_template: str,
    ) -> list[list[DecisionScore]]:
        group_lists = [list(group) for group in groups]
        self.packed_calls.append((query, group_lists, prompt_template))
        return [
            [
                DecisionScore(
                    score=self.scores_by_text[text][0],
                    tokens=self.scores_by_text[text][1],
                )
                for text in group
            ]
            for group in group_lists
        ]


ALPHA = Chunk(text="alpha body", file="lib.py", start_line=1, end_line=2, variant="word")
BETA = Chunk(text="beta body", file="lib.py", start_line=4, end_line=5, variant="word")
GAMMA = Chunk(text="gamma body", file="lib.py", start_line=7, end_line=8, variant="word")


def _write_parent_run(tmp_path: Path) -> Path:
    run_dir = tmp_path / "runs" / "parent"
    run_dir.mkdir(parents=True)
    queries = (
        Query(
            id="q-0001",
            text="where is beta",
            target=CodeSpan(file="lib.py", start_line=4, end_line=5),
            origin="legacy",
        ),
        Query(
            id="q-0002",
            text="where is alpha",
            target=CodeSpan(file="lib.py", start_line=1, end_line=2),
            origin="legacy",
        ),
    )
    ranked = (
        RankedResult(query_id="q-0001", chunk=ALPHA, score=0.9, rank=1, backend="cosine"),
        RankedResult(query_id="q-0001", chunk=BETA, score=0.8, rank=2, backend="cosine"),
        RankedResult(query_id="q-0001", chunk=GAMMA, score=0.7, rank=3, backend="cosine"),
        RankedResult(query_id="q-0002", chunk=GAMMA, score=0.9, rank=1, backend="cosine"),
        RankedResult(query_id="q-0002", chunk=ALPHA, score=0.8, rank=2, backend="cosine"),
    )
    manifest: dict[str, object] = {
        "schema_version": 1,
        "run_id": "parent",
        "recipe": "retrieval",
        "created_at": "2026-12-23T00:00:00+00:00",
        "status": "succeeded",
        "parent_run_id": None,
        "repo": {"path": str(tmp_path / "repo"), "revision": None, "files": 1},
        "queries": {"path": str(tmp_path / "q.json"), "count": 2, "digest": "qdigest"},
        "chunking": {"strategy": "word", "budget": 10, "unit": "words", "chunks": 3},
        "provider": {"name": "voyage", "model": "v4", "dimensions": 3},
        "config_digest": "parent-cfg",
        "package_version": "0.1.0",
        "python_version": "3.14.0",
        "usage": {"requests": 0, "input_tokens": 0, "cost_usd": 0.0},
        "metrics": {},
        "intervals": {},
        "artifacts": [],
        "errors": [],
    }
    (run_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    (run_dir / "chunks.jsonl").write_text(
        "\n".join(c.model_dump_json() for c in (ALPHA, BETA, GAMMA)) + "\n",
        encoding="utf-8",
    )
    (run_dir / "queries.jsonl").write_text(
        "\n".join(q.model_dump_json() for q in queries) + "\n", encoding="utf-8"
    )
    (run_dir / "ranked.jsonl").write_text(
        "\n".join(r.model_dump_json() for r in ranked) + "\n", encoding="utf-8"
    )
    return run_dir


def test_decider_pointwise_and_packed_modes(tmp_path: Path) -> None:
    parent_dir = _write_parent_run(tmp_path)
    scores = {
        ALPHA.text: (0.95, 11),
        BETA.text: (0.99, 13),
        GAMMA.text: (0.10, 7),
    }

    pointwise_provider = _DeterministicDecisionProvider(scores)
    pointwise = DeciderRunner().run(
        parent_dir,
        out_dir=tmp_path / "out-pw",
        mode="pointwise",
        pack_size=2,
        k_values=(1, 2),
        decider=pointwise_provider,
    )
    assert len(pointwise_provider.pointwise_calls) == 2
    assert not pointwise_provider.packed_calls
    assert pointwise_provider.pointwise_calls[0][2] == DEFAULT_POINTWISE_PROMPT
    assert pointwise.manifest["decider"]["mode"] == "pointwise"
    assert pointwise.manifest["decider"]["pack_size"] is None
    assert pointwise.manifest["decider"]["prompt_digest"] == prompt_digest(
        "pointwise", DEFAULT_POINTWISE_PROMPT, 2
    )
    # 5 candidate rows across 2 queries -> 5 fallback requests, 22+13+14 = 49 tokens.
    assert pointwise.usage.requests == 5
    assert pointwise.usage.input_tokens == 49
    assert pointwise.metrics["recall@1"] == 1.0
    assert [r.backend for r in pointwise.ranked] == ["decider-pointwise"] * 5

    packed_provider = _DeterministicDecisionProvider(scores)
    packed = DeciderRunner().run(
        parent_dir,
        out_dir=tmp_path / "out-pk",
        mode="packed",
        pack_size=2,
        k_values=(1, 2),
        decider=packed_provider,
    )
    # q-0001 has 3 items -> 2 packs ([0,1], [2]); q-0002 has 2 items -> 1 pack ([0,1]).
    assert len(packed_provider.packed_calls) == 3
    assert not packed_provider.pointwise_calls
    assert packed_provider.packed_calls[0][2] == DEFAULT_PACKED_PROMPT
    assert packed.manifest["decider"]["mode"] == "packed"
    assert packed.manifest["decider"]["pack_size"] == 2
    assert packed.manifest["decider"]["prompt_digest"] == prompt_digest(
        "packed", DEFAULT_PACKED_PROMPT, 2
    )
    # Fallback requests count distinct (query_id, pack_index) pairs -> 3.
    assert packed.usage.requests == 3
    assert packed.usage.input_tokens == 49
    assert packed.metrics["recall@1"] == 1.0
    assert [r.backend for r in packed.ranked] == ["decider-packed"] * 5

    decisions_lines = [
        json.loads(line)
        for line in (packed.child_dir / "decisions.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
        if line.strip()
    ]
    assert [(row["query_id"], row["pack_index"]) for row in decisions_lines] == [
        ("q-0001", 0),
        ("q-0001", 0),
        ("q-0001", 1),
        ("q-0002", 0),
        ("q-0002", 0),
    ]

    # Verify RunSpec/manifest JSON serialization preserved expected keys.
    saved_manifest = json.loads(
        (packed.child_dir / "manifest.json").read_text(encoding="utf-8")
    )
    assert saved_manifest["status"] == "succeeded"
    assert saved_manifest["decider"]["mode"] == "packed"
    assert saved_manifest["metrics"] == packed.metrics


def test_decider_rejects_invalid_mode_at_entry(tmp_path: Path) -> None:
    parent_dir = _write_parent_run(tmp_path)
    provider = _DeterministicDecisionProvider({})
    invalid = cast(ScoringMode, "pairwise")
    with pytest.raises(ValueError, match="mode must be 'pointwise' or 'packed'"):
        DeciderRunner().run(parent_dir, out_dir=tmp_path / "out", mode=invalid, decider=provider)
    with pytest.raises(ValueError, match="mode must be 'pointwise' or 'packed'"):
        prompt_digest("pairwise", DEFAULT_POINTWISE_PROMPT, 10)
