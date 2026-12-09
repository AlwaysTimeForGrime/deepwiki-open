"""Guard that the retired workflow and legacy modules stay gone."""

from __future__ import annotations

from pathlib import Path


def test_legacy_modules_are_gone() -> None:
    package = Path(__file__).parents[1] / "deepwiki_bench"
    assert not list(package.glob("workflow*.py"))
    assert not list(package.glob("results*.py"))
    for name in ("langfuse_export.py", "recipes.py", "legacy.py", "cache_compat.py"):
        assert not (package / name).exists()

    cli_package = Path(__file__).parents[1] / "deepwiki_bench_cli"
    for name in (
        "cli_results.py",
        "cli_runs.py",
        "cli_report.py",
        "cli_evaluation.py",
        "cli_postprocess.py",
        "cli_recipe.py",
        "cli_retrieve.py",
    ):
        assert not (cli_package / name).exists()
