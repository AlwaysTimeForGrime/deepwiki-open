"""Tests for the CLI-independent recipe compiler."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from deepwiki_bench.recipes import RecipeError, compile_recipe
from deepwiki_bench.workflow import RetrieveNode


def test_importing_core_does_not_import_cli() -> None:
    env = os.environ.copy()
    bench_root = str(Path(__file__).resolve().parents[1])
    env["PYTHONPATH"] = os.pathsep.join(filter(None, [bench_root, env.get("PYTHONPATH", "")]))
    code = (
        "import sys; import deepwiki_bench.recipes; "
        "assert not any(x.startswith('deepwiki_bench_cli') or x in ('click', 'rich') "
        "for x in sys.modules)"
    )
    result = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, env=env, check=False
    )
    assert result.returncode == 0, result.stderr


def test_compile_recipe_uses_plain_config_and_resolves_context(tmp_path: Path) -> None:
    config = {"recipes": {"basic": {"command": "retrieve", "repo": "source"}}}

    result = compile_recipe(config, tmp_path / "bench.toml", "basic")

    assert result.workflow.nodes[0].kind == "retrieve"
    assert result.repo == (tmp_path / "source").resolve()


def test_compile_recipe_reports_domain_errors(tmp_path: Path) -> None:
    with pytest.raises(RecipeError, match="unknown recipe") as caught:
        compile_recipe({}, tmp_path / "bench.toml", "missing")

    assert caught.value.code == "config_error"
    assert caught.value.exit_code == 2


def test_compile_recipe_applies_nested_overrides(tmp_path: Path) -> None:
    config = {"recipes": {"basic": {"nodes": [{"command": "retrieve"}]}}}

    result = compile_recipe(config, tmp_path / "bench.toml", "basic", ("nodes.0.top_k=4",))

    node = result.workflow.nodes[0]
    assert isinstance(node, RetrieveNode)
    assert node.top_k == 4
