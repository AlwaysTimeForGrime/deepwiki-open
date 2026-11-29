"""Click commands for publishing and indexing benchmark results."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import click
from rich.text import Text

from deepwiki_bench_cli import cli_render


def register_results_commands(
    cli: click.Group,
    cli_error: Callable[..., click.ClickException],
) -> None:
    """Attach the results command group to the main CLI."""

    @cli.group("results")
    def results_group() -> None:
        """Manage hierarchical benchmark results and documentation indexes."""

    @results_group.command("publish")
    @click.argument(
        "workflow_run_dir", type=click.Path(exists=True, file_okay=False, path_type=Path)
    )
    @click.option("--repo", required=True, help="Target codebase slug (e.g. codex-rs).")
    @click.option("--campaign", required=True, help="Research question slug (e.g. decider-quality).")
    @click.option("--experiment", required=True, help="Experiment comparison slug (e.g. packed-vs-pointwise).")
    @click.option("--variant", required=True, help="Configuration variant slug (e.g. voyage-context-4__pplx).")
    @click.option("--run-id", help="Explicit run ID (defaults to YYYY-MM-DDTHHMMZ).")
    @click.option("--notes", help="Human-readable run notes.")
    @click.option("--questions", type=click.Path(exists=True, dir_okay=False, path_type=Path), help="Dataset questions path.")
    @click.option("--artifact-root", type=click.Path(path_type=Path), help="Custom artifact directory root.")
    @click.option("--root", type=click.Path(path_type=Path), default=Path("docs/bench-results"), help="Bench results root directory.")
    @click.option("--archive-artifacts/--no-archive-artifacts", default=True, help="Archive raw runs into gitignored store.")
    @click.option("--force", is_flag=True, help="Overwrite existing run if ID collides.")
    @click.pass_context
    def results_publish(
        ctx: click.Context,
        workflow_run_dir: Path,
        repo: str,
        campaign: str,
        experiment: str,
        variant: str,
        run_id: str | None,
        notes: str | None,
        questions: Path | None,
        artifact_root: Path | None,
        root: Path,
        archive_artifacts: bool,
        force: bool,
    ) -> None:
        """Publish a completed workflow run into the bench-results hierarchy."""
        from deepwiki_bench import results

        settings = ctx.obj
        try:
            published_dir = results.publish_run(
                workflow_run_dir,
                root=root,
                repo=repo,
                campaign=campaign,
                experiment=experiment,
                variant=variant,
                run_id=run_id,
                notes=notes,
                questions=questions,
                artifact_root=artifact_root,
                archive_artifacts=archive_artifacts,
                force=force,
            )
            cli_render.console(plain=settings.plain).print(
                Text(f"Published run to {published_dir}", style="green")
            )
        except results.ResultsError as exc:
            raise cli_error(str(exc), code="results_error", exit_code=2) from exc

    @results_group.command("index")
    @click.option(
        "--root",
        type=click.Path(path_type=Path),
        default=Path("docs/bench-results"),
        help="Bench results root directory.",
    )
    @click.option("--check", is_flag=True, help="Exit 1 if any generated indexes are stale.")
    @click.pass_context
    def results_index(ctx: click.Context, root: Path, check: bool) -> None:
        """Regenerate AGENTS.md, INDEX.md, and index.json across the hierarchy."""
        from deepwiki_bench import results

        settings = ctx.obj
        stale = results.index_results(root, check=check)
        if check:
            if stale:
                for path in stale:
                    click.echo(f"STALE: {path}", err=True)
                raise cli_error(
                    f"{len(stale)} index file(s) are stale. Run 'deepwiki-bench results index' to update.",
                    code="stale_index",
                    exit_code=1,
                )
            cli_render.console(plain=settings.plain).print(
                Text("All bench-results indexes are up to date.", style="green")
            )
        else:
            cli_render.console(plain=settings.plain).print(
                Text(f"Indexed results under {root}", style="green")
            )
