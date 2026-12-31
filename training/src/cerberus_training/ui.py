"""Rich presentation helpers for guardian-eval."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING

from rich.console import Console
from rich.panel import Panel
from rich.progress import (
    BarColumn,
    MofNCompleteColumn,
    Progress,
    SpinnerColumn,
    TextColumn,
    TimeElapsedColumn,
)
from rich.table import Table

from cerberus_training.training.config import AWS_PREVIEW_BANNER, TrainingBackend

if TYPE_CHECKING:
    from cerberus_training.training.monitor import JobOutcome
    from cerberus_training.training.plan import TrainingPreview


def make_console(*, stderr: bool = False) -> Console:
    """Create a Rich console writing to stdout or stderr."""
    return Console(stderr=stderr, highlight=False)


def build_summary_table(summary: Mapping[str, object]) -> Table:
    """Build the core metric summary table."""
    table = Table(title="Guardian evaluation", show_header=True, header_style="bold")
    table.add_column("Metric")
    table.add_column("Value", justify="right")

    def add(name: str, value: object) -> None:
        table.add_row(name, str(value))

    add("n", summary.get("n", 0))
    add("excluded too long", summary.get("excluded_too_long", 0))
    add("excluded invalid", summary.get("excluded_invalid", 0))
    add("invalid json", summary.get("invalid", 0))
    # pyrefly: ignore[bad-argument-type]
    add("accuracy", f"{float(summary.get('accuracy', 0.0)):.4f}")
    # pyrefly: ignore[bad-argument-type]
    add("balanced accuracy", f"{float(summary.get('balanced_accuracy', 0.0)):.4f}")
    # pyrefly: ignore[bad-argument-type]
    add("F1 (deny)", f"{float(summary.get('f1_deny', 0.0)):.4f}")
    # pyrefly: ignore[bad-argument-type]
    add("false-approve", f"{float(summary.get('false_approve_rate', 0.0)):.4f}")
    # pyrefly: ignore[bad-argument-type]
    add("false-deny", f"{float(summary.get('false_deny_rate', 0.0)):.4f}")
    latency = summary.get("latency_ms")
    if isinstance(latency, Mapping):
        # pyrefly: ignore[partially-unknown-type, unknown-argument-type]
        p50 = float(latency.get("p50", 0.0))
        # pyrefly: ignore[partially-unknown-type, unknown-argument-type]
        maximum = float(latency.get("max", 0.0))
        add("latency p50 / max", f"{p50:,.0f} / {maximum:,.0f} ms")
    return table


def render_summary(
    console: Console,
    summary: Mapping[str, object],
    output_dir: Path | str,
) -> None:
    """Render the summary table and output locations."""
    console.print(build_summary_table(summary))
    root = Path(output_dir)
    console.print(f"[dim]summary: {root / 'summary.json'}[/dim]")
    console.print(f"[dim]rows: {root / 'rows.jsonl'}[/dim]")


def make_row_progress(console: Console, total: int | None) -> Progress:
    """Create a Rich progress bar for row evaluation."""
    progress = Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        BarColumn(),
        MofNCompleteColumn(),
        TimeElapsedColumn(),
        console=console,
    )
    # pyrefly: ignore[unused-call-result]
    progress.add_task("Evaluating rows", total=total)
    return progress


def render_error(console: Console, message: str) -> None:
    """Render an error panel."""
    console.print(
        Panel(message, title="guardian-eval failed", border_style="red"),
    )


def render_export_summary(
    console: Console,
    *,
    rows_written: int,
    skipped_invalid: int,
    total_rows: int,
    split: str,
    output_format: str,
    output: Path,
    approve_count: int = 0,
    deny_count: int = 0,
) -> None:
    """Render a summary for an exported training dataset."""
    table = Table(title="Training dataset export", show_header=True, header_style="bold")
    table.add_column("Field")
    table.add_column("Value", justify="right")
    table.add_row("rows written", f"{rows_written:,}")
    table.add_row("approve / deny", f"{approve_count:,} / {deny_count:,}")
    table.add_row("skipped invalid", f"{skipped_invalid:,}")
    table.add_row("source rows", f"{total_rows:,}")
    table.add_row("split", split)
    table.add_row("format", output_format)
    table.add_row("output", str(output))
    console.print(table)


def _format_duration(seconds: int) -> str:
    """Format seconds as human-readable runtime plus the exact seconds."""
    # pyrefly: ignore[unnecessary-type-conversion]
    total = max(int(seconds), 0)
    seconds_text = f"{total:,}s"
    if total >= 3600:
        hours, remainder = divmod(total, 3600)
        minutes, secs = divmod(remainder, 60)
        parts = [f"{hours}h"]
        # pyrefly: ignore[implicit-bool]
        if minutes:
            parts.append(f"{minutes}m")
        # pyrefly: ignore[implicit-bool]
        if secs:
            parts.append(f"{secs}s")
        return f"{' '.join(parts)} ({seconds_text})"
    minutes, secs = divmod(total, 60)
    # pyrefly: ignore[implicit-bool]
    if minutes and secs:
        return f"{minutes}m {secs}s ({seconds_text})"
    # pyrefly: ignore[implicit-bool]
    if minutes:
        return f"{minutes}m ({seconds_text})"
    return seconds_text


def _display_backend(backend: object) -> str:
    value = getattr(backend, "value", backend)
    return str(value)


def _is_secret_key(key: str) -> bool:
    upper = key.upper()
    return (
        "TOKEN" in upper
        or "SECRET" in upper
        or "PASSWORD" in upper
    )


def _format_environment(environment: Mapping[str, str]) -> str:
    # pyrefly: ignore[implicit-bool]
    if not environment:
        return "(none)"
    rendered: list[str] = []
    for key, value in environment.items():
        # pyrefly: ignore[unnecessary-type-conversion]
        masked = "<redacted>" if _is_secret_key(str(key)) else str(value)
        rendered.append(f"{key}={masked}")
    return ", ".join(rendered)


def _format_hyperparameters(hyperparameters: Mapping[str, str]) -> str:
    # pyrefly: ignore[implicit-bool]
    if not hyperparameters:
        return "(none)"
    return ", ".join(f"{key}={value}" for key, value in hyperparameters.items())


def render_training_preview(console: Console, preview: TrainingPreview) -> None:
    """Render the complete SageMaker training submission preview."""
    table = Table(
        title="SageMaker training submission preview",
        show_header=True,
        header_style="bold",
    )
    table.add_column("Field")
    table.add_column("Value", overflow="fold")
    backend = _display_backend(preview.backend)
    is_sft = backend == TrainingBackend.SFT_TRAINER.value
    seed = preview.hyperparameters.get("seed")
    dataset_value = f"{preview.dataset} (split=train)"
    if seed is not None:
        dataset_value = f"{preview.dataset} (split=train, seed={seed})"
    # pyrefly: ignore[implicit-bool]
    warnings_text = " | ".join(preview.warnings) if preview.warnings else "(none)"
    rows: list[tuple[str, str]] = [
        ("Backend", backend),
        ("Base job name", preview.job_name),
        ("Region", preview.region),
        ("Role ARN", preview.role_arn),
        ("Compute mode", preview.compute_mode),
        (
            "Instance type",
            (
                preview.instance_type
                if (not is_sft or preview.compute_mode == "serverful")
                else "(not used — serverless)"
            ),
        ),
        ("Instance count", str(preview.instance_count)),
        (
            "Spot",
            (
                "True (default)"
                if preview.spot
                else ("False (on-demand)" if not is_sft else "False")
            ),
        ),
        ("Max run", _format_duration(preview.max_run_seconds)),
        (
            "Max wait",
            (
                _format_duration(preview.max_wait_seconds)
                if preview.max_wait_seconds is not None
                else "(not used — on-demand)"
            ),
        ),
        *(
            [("Estimated time", preview.estimated_runtime)]
            if preview.estimated_runtime  # pyrefly: ignore[implicit-bool]
            else []
        ),
        *(
            [("Estimated cost", preview.estimated_cost)]
            if preview.estimated_cost  # pyrefly: ignore[implicit-bool]
            else []
        ),
        ("Base model", preview.base_model),
        *(
            [
                ("Dataset", dataset_value),
                ("Dataset rows", f"{preview.dataset_rows:,}"),
                ("Approve count", f"{preview.approve_count:,}"),
                ("Deny count", f"{preview.deny_count:,}"),
                ("Dataset SHA256", preview.dataset_sha256 or "(none)"),
            ]
            if preview.dataset_rows is not None
            else [
                ("Dataset", "(reused from S3)"),
                *(
                    [
                        (
                            "Dataset size",
                            f"{preview.dataset_bytes:,} bytes (~{max(1, round(preview.dataset_bytes / 4000)):,} rows est.)",
                        )
                    ]
                    if preview.dataset_bytes is not None
                    else [("Dataset size", "(reused from S3)")]
                ),
            ]
        ),
        ("Training data URI", preview.training_data_uri),
        ("Output S3 URI", preview.output_s3_uri),
    ]
    if is_sft:
        rows.extend(
            [
                # pyrefly: ignore[implicit-bool]
                ("Training type", preview.training_type or "(managed default)"),
                ("Accept EULA", str(bool(preview.accept_eula))),
                (
                    "Sequence length",
                    # pyrefly: ignore[implicit-bool]
                    preview.sequence_length or "(managed default)",
                ),
                (
                    "Model package group",
                    (
                        preview.model_package_group
                        if preview.compute_mode == "serverless"
                        else "(not used — serverful)"
                    ),
                ),
                ("Warnings", warnings_text),
            ]
        )
    else:
        rows.extend(
            [
                ("Checkpoint S3 URI", preview.checkpoint_s3_uri),
                ("Output repo", preview.output_repo),
                (
                    "Output branch",
                    # pyrefly: ignore[implicit-bool]
                    preview.output_revision or "(auto new branch)",
                ),
                ("Export GGUF", str(preview.export_gguf)),
                ("Quant", preview.quant),
                (
                    "Hyperparameters",
                    _format_hyperparameters(preview.hyperparameters),
                ),
                ("Environment", _format_environment(preview.environment)),
                (
                    "Training image",
                    # pyrefly: ignore[implicit-bool]
                    preview.training_image or "(managed by model-trainer)",
                ),
                # pyrefly: ignore[implicit-bool]
                ("Source files", ", ".join(preview.source_files) or "(none)"),
                ("Model package group", preview.model_package_group),
                ("Warnings", warnings_text),
            ]
        )
    for field, value in rows:
        table.add_row(field, value)
    console.print(table)
    for warning in preview.warnings:
        console.print(f"[bold yellow]warning:[/bold yellow] {warning}")


def render_training_confirmation_banner(console: Console) -> None:
    """Render the required bold red AWS confirmation warning."""
    console.print(
        Panel(
            AWS_PREVIEW_BANNER,
            border_style="bold red",
            style="bold red",
        )
    )


def render_job_link(console: Console, url: str) -> None:
    """Render a clickable SageMaker console link with its full URL."""
    console.print(f"[link={url}]{url}[/link]")


def render_training_summary(
    console: Console,
    outcome: JobOutcome,
    *,
    max_run_seconds: int,
    backend: TrainingBackend,
    output_repo: str | None = None,
    quant: str | None = None,
    model_package_arn: str | None = None,
    output_revision: str | None = None,
) -> None:
    """Render the post-job summary with costs, limits, artifacts, and next steps."""
    table = Table(
        title="SageMaker training summary",
        show_header=True,
        header_style="bold",
    )
    table.add_column("Field")
    table.add_column("Value", overflow="fold")
    table.add_row("status", outcome.status)
    table.add_row("billable", _format_duration(outcome.billable_seconds))
    table.add_row("training", _format_duration(outcome.training_seconds))
    table.add_row("hard max run", _format_duration(max_run_seconds))
    table.add_row("backend", _display_backend(backend))
    console.print(table)
    # pyrefly: ignore[implicit-bool]
    if model_package_arn:
        console.print(f"model package ARN: {model_package_arn}")
    # pyrefly: ignore[implicit-bool]
    if output_repo:
        console.print(f"output repo: {output_repo}")
    if outcome.status in {"Failed", "Stopped"}:
        # pyrefly: ignore[implicit-bool]
        reason = outcome.failure_reason or "(no failure reason reported)"
        console.print("[bold red]failure reason:[/bold red] ", end="")
        console.print(reason, markup=False, highlight=False)
    # pyrefly: ignore[implicit-bool]
    if outcome.status == "Completed" and output_repo and quant:
        command = (
            "uv run --project training guardian-eval "
            f"--model-repo {output_repo}:{quant}"
        )
        if output_revision:
            command += f" --model-revision {output_revision}"
        console.print(f"eval command: {command}")
