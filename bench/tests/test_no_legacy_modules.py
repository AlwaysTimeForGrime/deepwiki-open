"""Guard that the retired workflow and legacy modules stay gone."""

from __future__ import annotations

from pathlib import Path


def test_legacy_modules_are_gone() -> None:
    package = Path(__file__).parents[1] / "deepwiki_bench"
    for name in ("workflow.py", "recipes.py", "legacy.py", "cache_compat.py"):
        assert not (package / name).exists()
