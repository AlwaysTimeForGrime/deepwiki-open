"""Packaging contract tests for the benchmark project."""

from __future__ import annotations

import tomllib
from pathlib import Path


def test_observability_extra_is_removed() -> None:
    bench_dir = Path(__file__).parents[1]
    pyproject = bench_dir / "pyproject.toml"
    text = pyproject.read_text(encoding="utf-8")
    data = tomllib.loads(text)

    assert "observability" not in data["project"].get("optional-dependencies", {})
    assert "langfuse" not in text.lower()
    assert not (bench_dir / "deepwiki_bench" / "langfuse_export.py").exists()

    lock = (bench_dir / "uv.lock").read_text(encoding="utf-8")
    assert "langfuse" not in lock.lower()
