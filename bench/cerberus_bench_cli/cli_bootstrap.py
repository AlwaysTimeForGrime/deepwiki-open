"""Click commands for initializing configuration and shell completion."""

from __future__ import annotations

import json
import os
from collections.abc import Callable
from pathlib import Path

import click
from rich.text import Text

# pyrefly: ignore[missing-import]
from cerberus_bench_cli import cli_render


CONFIG_TEMPLATE = """# Cerberus Bench configuration
[bench]
repo = {repo}
runs_dir = "runs"

[corpus]
extensions = [".rs"]
exclude = ["target/**", ".git/**"]
stride = 1

[chunking]
strategy = "cast"
budget = 1400
word_budget = 350
word_overlap = 100

[queries]
path = {questions}
k = [1, 5, 10]

[embedding]
provider = "voyage-context"
model = "voyage-context-4"
dimensions = 1024

[cost]
max_usd = 5.0

[output]
report = true

[profiles.ci]
format = "json"
yes = true
max_usd = 20.0
"""


def register_bootstrap_commands(
    cli: click.Group,
    *,
    cli_error: Callable[..., click.ClickException],
    questions_path: Callable[..., Path | None],
) -> None:
    """Attach config initialization and shell completion commands."""

    @cli.command("completion")
    @click.argument("shell", type=click.Choice(["bash", "zsh", "fish", "powershell"]), required=False)
    def completion(shell: str | None) -> None:
        """Print a shell completion script."""
        from click.shell_completion import (
            BashComplete,
            FishComplete,
            PowerShellComplete,
            ZshComplete,
        )

        selected = shell or ("powershell" if os.name == "nt" else "bash")
        classes = {
            "bash": BashComplete,
            "zsh": ZshComplete,
            "fish": FishComplete,
            "powershell": PowerShellComplete,
        }
        click.echo(classes[selected](cli, {}, "cerberus-bench", "_CERBERUS_BENCH_COMPLETE").source())

    @cli.command()
    @click.option("--repo", "repo_value", type=click.Path(path_type=str), default=None)
    @click.option("--questions", "questions_value", type=click.Path(path_type=str), default=None)
    @click.option("--force", is_flag=True)
    @click.option("--no-input", "no_input_flag", is_flag=True)
    @click.pass_context
    def init(
        ctx: click.Context,
        repo_value: str | None,
        questions_value: str | None,
        force: bool,
        no_input_flag: bool,
    ) -> None:
        """Create a bench.toml."""
        from dataclasses import replace

        settings = replace(ctx.obj, no_input=ctx.obj.no_input or no_input_flag)
        target = settings.config_path
        if target.exists() and not force:
            raise cli_error(
                f"config already exists: {target}",
                hint="Pass --force to overwrite.",
                code="config_error",
                exit_code=2,
            )
        repo = repo_value or (str(settings.repo) if settings.repo else None)
        questions = questions_value or (
            str(questions_path(settings, None)) if questions_path(settings, None) else None
        )
        if repo is None and settings.no_input:
            raise cli_error("--repo is required with --no-input.", code="usage_error", exit_code=2)
        if repo is None:
            repo = click.prompt("Repository path")
        if questions is None and not settings.no_input:
            questions = click.prompt("Questions path", default="", show_default=False) or None
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            CONFIG_TEMPLATE.format(
                repo=json.dumps(str(Path(repo).expanduser().resolve())),
                questions=json.dumps(str(Path(questions).expanduser().resolve())) if questions else '""',
            ),
            encoding="utf-8",
        )
        cli_render.console(plain=settings.plain).print(Text(f"wrote {target}", style="green"))
        cli_render.console(plain=settings.plain).print(Text("Next  cerberus-bench doctor", style="dim"))
