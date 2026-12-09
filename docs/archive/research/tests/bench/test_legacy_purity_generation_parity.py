from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = ROOT / "tests" / "fixtures" / "legacy" / "decider-generation.json"


def _load_script(name: str):
    path = ROOT / "scripts" / name
    spec = importlib.util.spec_from_file_location(f"parity_{name[:-3]}", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_purity_measure_matches_package_evaluator_and_preserves_legacy_shape(monkeypatch):
    purity = _load_script("eval_purity.py")
    fixture = json.loads((ROOT / "tests" / "fixtures" / "legacy" / "rerank-purity.json").read_text())
    monkeypatch.setattr(purity, "ENC", type("Encoder", (), {"encode": lambda self, text: text.split()})())

    calls = []
    original = getattr(purity, "PurityEvaluator", None)

    class SpyEvaluator:
        def __init__(self, *args, **kwargs):
            calls.append((args, kwargs))
            self._delegate = original(*args, **kwargs)

        def evaluate(self, *args, **kwargs):
            return self._delegate.evaluate(*args, **kwargs)

    assert original is not None
    monkeypatch.setattr(purity, "PurityEvaluator", SpyEvaluator)
    actual = purity.measure(fixture["corpus"], fixture["queries"], [fixture["cached_order"]], 3)

    assert calls
    assert set(actual) == {
        "line_purity", "token_purity", "spill_rate", "tokens", "hits",
        "hit_line_purity", "hit_token_purity", "hit_spill", "coverage",
    }
    assert actual["hits"] == 1
    assert actual["coverage"] == 1.0
    assert actual["line_purity"] == pytest.approx(1 / 4)
    assert actual["token_purity"] == pytest.approx(3 / 10)


def test_generation_helpers_match_package_evaluator_without_provider_or_network(monkeypatch):
    generation = _load_script("eval_generation.py")
    fixture = json.loads(FIXTURE.read_text())

    def forbidden(*args, **kwargs):
        raise AssertionError("offline parity helpers must not call a provider")

    monkeypatch.setattr(generation, "generate", forbidden)
    monkeypatch.setattr(generation, "judge", forbidden)
    original = getattr(generation, "GenerationEvaluator", None)
    calls = []

    class SpyGenerationEvaluator:
        def __init__(self, *args, **kwargs):
            calls.append((args, kwargs))
            self._delegate = original(*args, **kwargs)

        def evaluate(self, *args, **kwargs):
            return self._delegate.evaluate(*args, **kwargs)

    assert original is not None
    monkeypatch.setattr(generation, "GenerationEvaluator", SpyGenerationEvaluator)

    coverage = generation.symbol_coverage(fixture["symbols"], fixture["context"], fixture["page"])
    assert coverage == fixture["expected_symbol_coverage"]

    valid, total = generation.groundedness(ROOT / "tests" / "fixtures" / "legacy", fixture["citation_text"])
    assert [valid, total] == [2, 3]
