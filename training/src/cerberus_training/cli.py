"""Typer command line entry point for Guardian evaluation."""

from __future__ import annotations

from rich.progress import Progress
import logging
import math
import os
import sys
import tempfile
import threading
from pathlib import Path
from typing import Annotated, Any, Callable, Literal, assert_never

import boto3
import httpx
import questionary
import typer
from botocore.exceptions import BotoCoreError, ClientError
from huggingface_hub.errors import HfHubHTTPError, HFValidationError
from pydantic import ValidationError
from rich.console import Console
from rich.logging import RichHandler
from typer.completion import install_callback, show_callback

from cerberus_training.dashboard import serve_dashboard
from cerberus_training.eval import load_eval_dataset, run
from cerberus_training.export import (
    ExportFormat,
    export_training_dataset,
    load_training_dataset,
)
from cerberus_training.metrics import EvalRecord
from cerberus_training.server import (
    ensure_llama_server,
    is_local,
    is_server_ready,
    parse_endpoint,
)
from cerberus_training.settings import GuardianSettings, merge_settings
from cerberus_training.training.config import (
    DEFAULT_MAX_WAIT_PADDING_SECONDS,
    TrainingBackend,
    TrainingSettings,
    merge_training_settings,
    resolve_hf_token,
    validate_backend_constraints,
)
from cerberus_training.training.diagnostics import format_exception
from cerberus_training.training.model_trainer import submit_model_trainer
from cerberus_training.training.monitor import (
    JobOutcome,
    console_job_url,
    get_training_job,
    wait_for_job,
)
from cerberus_training.training.plan import TrainingPlan, build_training_plan
from cerberus_training.training.preflight import (
    AwsIdentity,
    ensure_output_repo,
    resolve_aws_identity,
    upload_dataset,
    validate_hf_access,
    validate_sagemaker_role,
    verify_dataset_s3_uri,
)
from cerberus_training.training.sft_trainer import submit_sft_trainer
from cerberus_training.training.submission import SubmittedJob
from cerberus_training.training.tracking import (
    build_model_version_request,
    build_training_run_params,
    build_training_run_tags,
    outcome_metrics,
    outcome_tags,
    terminal_run_status,
)
from cerberus_training.tracking import GuardianTracking
from cerberus_training.ui import (
    make_console,
    make_row_progress,
    render_error,
    render_export_summary,
    render_job_link,
    render_summary,
    render_training_confirmation_banner,
    render_training_preview,
    render_training_summary,
)

HELP_CONTEXT = {"help_option_names": ["-h", "--help"]}
TRAINING_POLL_INTERVAL_SECONDS = 10.0
_NON_TERMINAL_CONSOLE_WIDTH = 200
EVAL_EPILOG = """
[bold]Examples[/bold]

  [cyan]uv run --project training guardian-eval[/cyan] --sample 100 --seed 2026 --output results/english-100

  [cyan]uv run --project training guardian-eval[/cyan] --base-url http://192.168.1.50:8080 --workers 4 --sample 100

  [cyan]uv run --project training guardian-eval[/cyan] --model-repo Janat96/guardian-qwen-latin-f16-q4_k_m.gguf:Q4_K_M --sample 100

  [cyan]uv run --project training guardian-eval export-sft[/cyan] --max-rows 50000 --output guardian-sft-pilot.jsonl

[dim]Settings can also come from GUARDIAN_* environment variables or a .env file;
explicit flags override them.[/dim]
"""
TRAIN_EPILOG = """
[bold]Examples[/bold]

  [cyan]uv run --project training guardian-eval train[/cyan] --dry-run

  [cyan]uv run --project training guardian-eval train[/cyan] --dry-run --max-rows 5000 --max-run 1800

  [cyan]uv run --project training guardian-eval train[/cyan] --yes --max-run 1800 --export-gguf --quant Q4_K_M

  [cyan]uv run --project training guardian-eval train[/cyan] --yes --backend sft-trainer --base-model huggingface-llm-qwen2-5-7b-instruct --max-rows 5000

[bold]Spot and cost controls[/bold]

  model-trainer uses SageMaker managed Spot training by default (pass
  --no-spot for on-demand instances); sft-trainer uses documented managed SFT
  (serverless by default, or plain TrainingJobCompute with --sft-compute
  serverful; no Spot). The hard runtime limit defaults to 30 minutes
  (--max-run 1800), and for Spot jobs --max-wait defaults to max_run + 1800
  (must be greater than --max-run). Training data comes from the dataset train
  split only; the validation split is never used. The preview and red
  confirmation banner always print before submission. --yes skips the
  confirmation prompt only, and --dry-run exits before any AWS or Hugging
  Face writes.
"""
UI_EPILOG = """
[bold]Examples[/bold]

  [cyan]uv run --project training guardian-eval ui[/cyan]

  [cyan]uv run --project training guardian-eval ui[/cyan] --results-dir results --port 8050 --no-open

  [cyan]uv run --project training guardian-eval ui[/cyan] --mlflow-tracking-uri http://127.0.0.1:5000 --mlflow-experiment guardian-eval
"""
SFT_EPILOG = """
[bold]Examples[/bold]

  [cyan]uv run --project training guardian-eval export-sft[/cyan] --output guardian-sft-train.jsonl

  [cyan]uv run --project training guardian-eval export-sft[/cyan] --format prompt-completion --output sagemaker-sft-train.jsonl

  [cyan]uv run --project training guardian-eval export-sft[/cyan] --max-rows 50000 --output guardian-sft-pilot-50k.jsonl

The `messages` format is SageMaker SFT format 1 / Vertex chat / HF TRL;
`prompt-completion` is SageMaker SFT format 2 (`system`, `prompt`, `completion`).
"""

app = typer.Typer(
    add_completion=False,
    add_help_option=False,
    no_args_is_help=True,
    rich_markup_mode="rich",
    pretty_exceptions_enable=False,
    context_settings=HELP_CONTEXT,
    epilog=EVAL_EPILOG,
)


def _help_callback(
    ctx: typer.Context,
    param: typer.CallbackParam,
    value: bool,
) -> bool:
    del param
    if value and not ctx.resilient_parsing:
        typer.echo(ctx.get_help())
        ctx.exit()
    return value


def confirm_server_start(settings: GuardianSettings, _console: Console) -> bool:
    """Ask before starting a local llama-server in interactive sessions."""
    del _console
    endpoint = parse_endpoint(settings.base_url)
    if not is_local(endpoint.host):
        return True
    if settings.no_start_server or settings.yes or settings.no_input:
        return True
    if not sys.stdin.isatty():
        return True
    if is_server_ready(settings.base_url):
        return True
    # pyrefly: ignore[explicit-any-use]
    answer = questionary.confirm(
        f"No llama-server is responding at {settings.base_url}. "
        f"Start one from {settings.model_repo}? (it may download the model)",
        default=True,
    ).ask()
    # pyrefly: ignore[explicit-any-use]
    return bool(answer)


def _configure_logging(console: Console) -> None:
    handler = RichHandler(
        console=console,
        show_path=False,
        show_time=False,
        markup=False,
    )
    logging.basicConfig(
        level=logging.WARNING,
        format="%(message)s",
        handlers=[handler],
        force=True,
    )
    logging.getLogger("cerberus_training").setLevel(logging.INFO)


def _row_progress_callback(progress: Progress, task_id: int) -> Callable[[int, int | None, EvalRecord], None]:
    def on_row(completed: int, target: int | None, record: EvalRecord) -> None:
        del completed, target
        progress.update(
            # pyrefly: ignore[bad-argument-type]
            task_id,
            advance=1,
            description=(
                # pyrefly: ignore[implicit-bool]
                f"row {record.index} expected={record.expected} "
                f"predicted={record.predicted or 'invalid'}"
            ),
        )

    return on_row


def _fmt_default(field: str) -> str:
    # Pylint treats Pydantic's model_fields descriptor as a non-subscriptable property.
    # pyrefly: ignore[explicit-any-use]
    default = GuardianSettings.model_fields[field].default  # pylint: disable=unsubscriptable-object
    if default is None:
        return "auto"
    if isinstance(default, bool):
        return str(default).lower()
    # pyrefly: ignore[explicit-any-use]
    return str(default)


def _option(
    field: str,
    *flags: str,
    metavar: str,
    help: str,
    panel: str,
# pyrefly: ignore[explicit-any]
) -> Any:
    return typer.Option(
        *flags,
        metavar=metavar,
        help=f"{help}\n[dim]default: {_fmt_default(field)}[/dim]",
        rich_help_panel=panel,
    )


@app.callback(invoke_without_command=True)
def evaluate(
    ctx: typer.Context,
    dataset: Annotated[
        str | None,
        _option(
            "dataset",
            "--dataset",
            "-d",
            metavar="REPO_ID",
            help="Hugging Face dataset repo ID.",
            panel="Dataset & model",
        ),
    ] = None,
    split: Annotated[
        str | None,
        _option(
            "split",
            "--split",
            metavar="SPLIT",
            help="Dataset split to evaluate.",
            panel="Dataset & model",
        ),
    ] = None,
    model_repo: Annotated[
        str | None,
        _option(
            "model_repo",
            "--model-repo",
            metavar="REPO_ID[:QUANT]",
            help="HF GGUF repo passed to llama-server -hf.",
            panel="Dataset & model",
        ),
    ] = None,
    model_revision: Annotated[
        str | None,
        _option(
            "model_revision",
            "--model-revision",
            metavar="REVISION",
            help="Model/branch revision recorded for MLflow lineage.",
            panel="Dataset & model",
        ),
    ] = None,
    model: Annotated[
        str | None,
        _option(
            "model",
            "--model",
            metavar="NAME",
            help="Model name sent to llama-server.",
            panel="Dataset & model",
        ),
    ] = None,
    base_url: Annotated[
        str | None,
        _option(
            "base_url",
            "--base-url",
            "-b",
            metavar="URL",
            help="llama-server root URL (without /v1).",
            panel="Server",
        ),
    ] = None,
    llama_server: Annotated[
        str | None,
        _option(
            "llama_server",
            "--llama-server",
            metavar="CMD_OR_PATH",
            help="llama-server executable name or path.",
            panel="Server",
        ),
    ] = None,
    no_start_server: Annotated[
        bool | None,
        _option(
            "no_start_server",
            "--no-start-server",
            metavar="FLAG",
            help="Require an already-running server instead of starting one.",
            panel="Server",
        ),
    ] = None,
    server_startup_timeout: Annotated[
        float | None,
        _option(
            "server_startup_timeout",
            "--server-startup-timeout",
            metavar="SECONDS",
            help="Seconds to wait for local llama-server readiness.",
            panel="Server",
        ),
    ] = None,
    max_context: Annotated[
        int | None,
        _option(
            "max_context",
            "--max-context",
            metavar="TOKENS",
            help="llama-server context window size.",
            panel="Server",
        ),
    ] = None,
    sampling_seed: Annotated[
        int | None,
        _option(
            "sampling_seed",
            "--sampling-seed",
            metavar="SEED",
            help="llama-server generation seed.",
            panel="Sampling",
        ),
    ] = None,
    temperature: Annotated[
        float | None,
        _option(
            "temperature",
            "--temperature",
            metavar="TEMP",
            help="llama-server sampling temperature.",
            panel="Sampling",
        ),
    ] = None,
    top_k: Annotated[
        int | None,
        _option(
            "top_k",
            "--top-k",
            metavar="N",
            help="Top-k sampling value (0 disables).",
            panel="Sampling",
        ),
    ] = None,
    top_p: Annotated[
        float | None,
        _option(
            "top_p",
            "--top-p",
            metavar="P",
            help="Nucleus sampling probability (1.0 disables).",
            panel="Sampling",
        ),
    ] = None,
    repeat_penalty: Annotated[
        float | None,
        _option(
            "repeat_penalty",
            "--repeat-penalty",
            metavar="PENALTY",
            help="Repetition penalty (1.0 disables).",
            panel="Sampling",
        ),
    ] = None,
    ngl: Annotated[
        str | None,
        _option(
            "ngl",
            "--ngl",
            metavar="N|AUTO|ALL",
            help="GPU layers for local llama-server startup.",
            panel="Server",
        ),
    ] = None,
    threads: Annotated[
        int | None,
        _option(
            "threads",
            "--threads",
            "-t",
            metavar="N",
            help="CPU threads for local llama-server startup.",
            panel="Server",
        ),
    ] = None,
    sample: Annotated[
        int | None,
        _option(
            "sample",
            "--sample",
            "-n",
            metavar="N",
            help="Number of valid rows to evaluate; 0 evaluates all rows.",
            panel="Evaluation",
        ),
    ] = None,
    seed: Annotated[
        int | None,
        _option(
            "seed",
            "--seed",
            metavar="SEED",
            help="Shuffle seed for deterministic row selection.",
            panel="Evaluation",
        ),
    ] = None,
    workers: Annotated[
        int | None,
        _option(
            "workers",
            "--workers",
            "-w",
            metavar="N",
            help="Concurrent evaluation requests / llama-server slots.",
            panel="Evaluation",
        ),
    ] = None,
    output_reserve: Annotated[
        int | None,
        _option(
            "output_reserve",
            "--output-reserve",
            metavar="TOKENS",
            help="Tokens reserved for the JSON response.",
            panel="Evaluation",
        ),
    ] = None,
    template_overhead: Annotated[
        int | None,
        _option(
            "template_overhead",
            "--template-overhead",
            metavar="TOKENS",
            help="Tokens reserved for the chat template wrapper.",
            panel="Evaluation",
        ),
    ] = None,
    timeout: Annotated[
        float | None,
        _option(
            "timeout",
            "--timeout",
            metavar="SECONDS",
            help="HTTP request timeout.",
            panel="Evaluation",
        ),
    ] = None,
    mlflow_enabled: Annotated[
        bool | None,
        _option(
            "mlflow_enabled",
            "--mlflow/--no-mlflow",
            metavar="FLAG",
            help="Log evaluation runs to MLflow.",
            panel="MLflow",
        ),
    ] = None,
    mlflow_tracking_uri: Annotated[
        str | None,
        _option(
            "mlflow_tracking_uri",
            "--mlflow-tracking-uri",
            metavar="URI",
            help="MLflow tracking URI (default: MLflow local store).",
            panel="MLflow",
        ),
    ] = None,
    mlflow_experiment: Annotated[
        str | None,
        _option(
            "mlflow_experiment",
            "--mlflow-experiment",
            metavar="NAME",
            help="MLflow experiment name for evaluation runs.",
            panel="MLflow",
        ),
    ] = None,
    mlflow_traces: Annotated[
        bool | None,
        _option(
            "mlflow_traces",
            "--mlflow-trace/--no-mlflow-trace",
            metavar="FLAG",
            help="Emit bounded per-row MLflow traces for evaluation runs.",
            panel="MLflow",
        ),
    ] = None,
    mlflow_trace_max_rows: Annotated[
        int | None,
        _option(
            "mlflow_trace_max_rows",
            "--mlflow-trace-max-rows",
            metavar="N",
            help="Maximum evaluation rows traced per run (0 disables).",
            panel="MLflow",
        ),
    ] = None,
    mlflow_capture_io: Annotated[
        bool | None,
        _option(
            "mlflow_capture_io",
            "--mlflow-capture-io/--no-mlflow-capture-io",
            metavar="FLAG",
            help="Capture redacted row input/output in MLflow traces.",
            panel="MLflow",
        ),
    ] = None,
    mlflow_judge_enabled: Annotated[
        bool | None,
        _option(
            "mlflow_judge_enabled",
            "--mlflow-judge/--no-mlflow-judge",
            metavar="FLAG",
            help="Enable opt-in LLM judge diagnostics (explicit model/base URL, your own credentials).",
            panel="MLflow diagnostics",
        ),
    ] = None,
    mlflow_judge_max_rows: Annotated[
        int | None,
        _option(
            "mlflow_judge_max_rows",
            "--mlflow-judge-max-rows",
            metavar="N",
            help="Maximum traced rows judged per run (0 disables judge calls).",
            panel="MLflow diagnostics",
        ),
    ] = None,
    mlflow_judge_seed: Annotated[
        int | None,
        _option(
            "mlflow_judge_seed",
            "--mlflow-judge-seed",
            metavar="SEED",
            help="Deterministic seed for judge row sampling.",
            panel="MLflow diagnostics",
        ),
    ] = None,
    mlflow_judge_model: Annotated[
        str | None,
        _option(
            "mlflow_judge_model",
            "--mlflow-judge-model",
            metavar="MODEL",
            help="Explicit judge model (required when judges are enabled).",
            panel="MLflow diagnostics",
        ),
    ] = None,
    mlflow_judge_base_url: Annotated[
        str | None,
        _option(
            "mlflow_judge_base_url",
            "--mlflow-judge-base-url",
            metavar="URL",
            help="Explicit OpenAI-compatible judge base URL (required when enabled).",
            panel="MLflow diagnostics",
        ),
    ] = None,
    mlflow_judge_criterion: Annotated[
        str | None,
        _option(
            "mlflow_judge_criterion",
            "--mlflow-judge-criterion",
            metavar="NAME",
            help="Versioned judge criterion (rationale_grounded).",
            panel="MLflow diagnostics",
        ),
    ] = None,
    mlflow_judge_timeout_seconds: Annotated[
        float | None,
        _option(
            "mlflow_judge_timeout_seconds",
            "--mlflow-judge-timeout-seconds",
            metavar="SECONDS",
            help="Per-call judge timeout.",
            panel="MLflow diagnostics",
        ),
    ] = None,
    mlflow_judge_max_concurrency: Annotated[
        int | None,
        _option(
            "mlflow_judge_max_concurrency",
            "--mlflow-judge-max-concurrency",
            metavar="N",
            help="Maximum concurrent judge calls.",
            panel="MLflow diagnostics",
        ),
    ] = None,
    mlflow_judge_max_input_chars: Annotated[
        int | None,
        _option(
            "mlflow_judge_max_input_chars",
            "--mlflow-judge-max-input-chars",
            metavar="CHARS",
            help="Maximum serialized judge input length after redaction/truncation.",
            panel="MLflow diagnostics",
        ),
    ] = None,
    output: Annotated[
        Path | None,
        _option(
            "output",
            "--output",
            "-o",
            metavar="DIR",
            help="Directory for summary.json and rows.jsonl.",
            panel="Output",
        ),
    ] = None,
    yes: Annotated[
        bool | None,
        _option(
            "yes",
            "--yes",
            "-y",
            metavar="FLAG",
            help="Skip interactive server startup confirmation.",
            panel="Interaction",
        ),
    ] = None,
    no_input: Annotated[
        bool | None,
        _option(
            "no_input",
            "--no-input",
            metavar="FLAG",
            help="Disable interactive prompts.",
            panel="Interaction",
        ),
    ] = None,
    install_completion: Annotated[
        bool,
        typer.Option(
            "--install-completion",
            metavar="FLAG",
            callback=install_callback,
            is_eager=True,
            expose_value=False,
            help="Install completion for the current shell.",
            rich_help_panel="Utility",
        ),
    ] = False,
    show_completion: Annotated[
        bool,
        typer.Option(
            "--show-completion",
            metavar="FLAG",
            callback=show_callback,
            is_eager=True,
            expose_value=False,
            help="Show completion for the current shell, to copy or customize it.",
            rich_help_panel="Utility",
        ),
    ] = False,
    help_: Annotated[
        bool,
        typer.Option(
            "--help",
            "-h",
            metavar="FLAG",
            callback=_help_callback,
            is_eager=True,
            expose_value=False,
            help="Show this message and exit.",
            rich_help_panel="Utility",
        ),
    ] = False,
) -> None:
    """Evaluate the Guardian GGUF model against a Hugging Face dataset."""
    if ctx.invoked_subcommand is not None:
        return
    stdout_console = make_console()
    stderr_console = make_console(stderr=True)
    _configure_logging(stderr_console)

    try:
        settings = merge_settings(
            GuardianSettings(),
            {
                "dataset": dataset,
                "split": split,
                "base_url": base_url,
                "model_repo": model_repo,
                "model_revision": model_revision,
                "llama_server": llama_server,
                "no_start_server": no_start_server,
                "server_startup_timeout": server_startup_timeout,
                "model": model,
                "sample": sample,
                "seed": seed,
                "sampling_seed": sampling_seed,
                "max_context": max_context,
                "output_reserve": output_reserve,
                "template_overhead": template_overhead,
                "temperature": temperature,
                "top_k": top_k,
                "top_p": top_p,
                "repeat_penalty": repeat_penalty,
                "ngl": ngl,
                "threads": threads,
                "timeout": timeout,
                "mlflow_enabled": mlflow_enabled,
                "mlflow_tracking_uri": mlflow_tracking_uri,
                "mlflow_experiment": mlflow_experiment,
                "mlflow_traces": mlflow_traces,
                "mlflow_trace_max_rows": mlflow_trace_max_rows,
                "mlflow_capture_io": mlflow_capture_io,
                "mlflow_judge_enabled": mlflow_judge_enabled,
                "mlflow_judge_max_rows": mlflow_judge_max_rows,
                "mlflow_judge_seed": mlflow_judge_seed,
                "mlflow_judge_model": mlflow_judge_model,
                "mlflow_judge_base_url": mlflow_judge_base_url,
                "mlflow_judge_criterion": mlflow_judge_criterion,
                "mlflow_judge_timeout_seconds": mlflow_judge_timeout_seconds,
                "mlflow_judge_max_concurrency": mlflow_judge_max_concurrency,
                "mlflow_judge_max_input_chars": mlflow_judge_max_input_chars,
                "output": output,
                "workers": workers,
                "yes": yes,
                "no_input": no_input,
            },
        )
    except ValidationError as exc:
        render_error(stderr_console, str(exc))
        raise typer.Exit(2) from exc

    if not confirm_server_start(settings, stderr_console):
        stderr_console.print("[yellow]Guardian evaluation cancelled.[/yellow]")
        raise typer.Exit(0)

    try:
        with ensure_llama_server(
            settings,
            Path(settings.output),
            on_line=lambda line: stderr_console.print(
                line, markup=False, highlight=False
            ),
        ):
            loaded = load_eval_dataset(settings.dataset, settings.split)
            total = settings.sample if settings.sample > 0 else None
            progress = make_row_progress(stderr_console, total)
            task_id = progress.task_ids[0]
            with progress:
                summary = run(
                    # pyrefly: ignore[bad-argument-type]
                    settings,
                    dataset=loaded,
                    on_row=_row_progress_callback(progress, task_id),
                )
    except (
        ConnectionError,
        FileNotFoundError,
        TimeoutError,
        RuntimeError,
        httpx.HTTPError,
        ValueError,
    ) as exc:
        render_error(stderr_console, str(exc))
        raise typer.Exit(2) from exc

    render_summary(stdout_console, summary, settings.output)


@app.command("export-sft", context_settings=HELP_CONTEXT, epilog=SFT_EPILOG)
def export_sft_command(
    dataset: Annotated[
        str,
        typer.Option(
            "--dataset",
            "-d",
            metavar="REPO_ID",
            help="Hugging Face dataset repo ID.",
        ),
    ] = "Janat96/guardian-dataset-english",
    split: Annotated[
        str,
        typer.Option(
            "--split",
            metavar="SPLIT",
            help="Dataset split (default train; validation is refused).",
        ),
    ] = "train",
    output: Annotated[
        Path,
        typer.Option(
            "--output",
            "-o",
            metavar="FILE",
            help="Output JSONL path.",
        ),
    ] = Path("guardian-sft-train.jsonl"),
    output_format: Annotated[
        ExportFormat,
        typer.Option(
            "--format",
            "-f",
            metavar="FORMAT",
            help="Output format: messages (SageMaker/Vertex/TRL) or prompt-completion (SageMaker format 2).",
        ),
    ] = ExportFormat.MESSAGES,
    max_rows: Annotated[
        int,
        typer.Option(
            "--max-rows",
            metavar="N",
            help="Deterministic subset size; 0 exports all rows.",
        ),
    ] = 0,
    seed: Annotated[
        int,
        typer.Option(
            "--seed",
            metavar="SEED",
            help="Sampling seed for --max-rows.",
        ),
    ] = 2026,
    help_: Annotated[
        bool,
        typer.Option(
            "--help",
            "-h",
            metavar="FLAG",
            callback=_help_callback,
            is_eager=True,
            expose_value=False,
            help="Show this message and exit.",
            rich_help_panel="Utility",
        ),
    ] = False,
) -> None:
    """Export a Hugging Face split as supervised fine-tuning JSONL."""
    stdout_console = make_console()
    stderr_console = make_console(stderr=True)
    _configure_logging(stderr_console)
    try:
        if split.strip().lower() == "validation":
            raise ValueError(
                "refusing to export validation split as training data; use --split train"
            )
        with stderr_console.status(f"Loading {dataset} (split={split})..."):
            loaded = load_training_dataset(dataset, split)
        with stderr_console.status(f"Exporting {len(loaded):,} rows to {output}..."):
            stats = export_training_dataset(
                loaded,
                output=output,
                fmt=output_format,
                split=split,
                max_rows=max_rows,
                seed=seed,
            )
    # pyrefly: ignore[unreachable-except-clause]
    except (ValueError, OSError, RuntimeError, ConnectionError) as exc:
        render_error(stderr_console, str(exc))
        raise typer.Exit(2) from exc

    render_export_summary(
        stdout_console,
        rows_written=stats.rows_written,
        skipped_invalid=stats.skipped_invalid,
        total_rows=stats.total_rows,
        split=stats.split,
        output_format=stats.format.value,
        output=stats.output,
        approve_count=stats.approve_count,
        deny_count=stats.deny_count,
    )


@app.command("ui", context_settings=HELP_CONTEXT, epilog=UI_EPILOG)
def ui_command(
    results_dir: Annotated[
        Path,
        typer.Option(
            "--results-dir",
            metavar="DIR",
            help="Directory containing Guardian eval runs.",
        ),
    ] = Path("guardian-results"),
    host: Annotated[
        str,
        typer.Option("--host", metavar="HOST", help="Dashboard bind host."),
    ] = "127.0.0.1",
    port: Annotated[
        int,
        typer.Option("--port", metavar="PORT", help="Dashboard bind port."),
    ] = 8050,
    open_browser: Annotated[
        bool,
        typer.Option(
            "--open/--no-open",
            metavar="FLAG",
            help="Open the dashboard in the browser.",
        ),
    ] = True,
    mlflow_tracking_uri: Annotated[
        str | None,
        typer.Option(
            "--mlflow-tracking-uri",
            metavar="URI",
            help="MLflow tracking URI to read evaluation runs from.",
        ),
    ] = None,
    mlflow_experiment: Annotated[
        str | None,
        typer.Option(
            "--mlflow-experiment",
            metavar="NAME",
            help="MLflow experiment name for evaluation runs.",
        ),
    ] = None,
    help_: Annotated[
        bool,
        typer.Option(
            "--help",
            "-h",
            metavar="FLAG",
            callback=_help_callback,
            is_eager=True,
            expose_value=False,
            help="Show this message and exit.",
            rich_help_panel="Utility",
        ),
    ] = False,
) -> None:
    """Serve the local Guardian evaluation dashboard."""
    # pyrefly: ignore[implicit-bool]
    tracking_uri = mlflow_tracking_uri or os.environ.get("GUARDIAN_MLFLOW_TRACKING_URI")
    experiment = (
        # pyrefly: ignore[implicit-bool]
        mlflow_experiment
        or os.environ.get("GUARDIAN_MLFLOW_EXPERIMENT")  # pyrefly: ignore[implicit-bool]
        or "guardian-eval"
    )
    serve_dashboard(
        results_dir,
        host=host,
        port=port,
        open_browser=open_browser,
        mlflow_tracking_uri=tracking_uri,
        mlflow_experiment=experiment,
    )


def _make_training_console(*, stderr: bool = False) -> Console:
    """Create a console that keeps the full AWS preview readable in logs/tests."""
    console = make_console(stderr=stderr)
    if console.is_terminal:
        return console
    return Console(
        stderr=stderr,
        highlight=False,
        width=_NON_TERMINAL_CONSOLE_WIDTH,
    )


def _submit_training_plan(
    settings: TrainingSettings,
    aws: AwsIdentity,
    plan: TrainingPlan,
    token: str,
) -> SubmittedJob:
    """Run the gated write/submit calls for the selected training backend."""
    backend = settings.backend
    match backend:
        case TrainingBackend.MODEL_TRAINER:
            ensure_output_repo(settings, token)
            if plan.dataset is not None:
                upload_dataset(aws, plan.locations.training_data_uri, plan.dataset.path)
            return submit_model_trainer(plan, token)
        case TrainingBackend.SFT_TRAINER:
            if plan.dataset is not None:
                upload_dataset(aws, plan.locations.training_data_uri, plan.dataset.path)
            return submit_sft_trainer(plan)
        case _:
            assert_never(backend)


def _start_log_streamer(trainer: object) -> threading.Thread | None:
    """Start SDK-provided log streaming in a daemon thread when available."""
    stream_logs = getattr(trainer, "stream_logs", None)
    if not callable(stream_logs):
        return None

    def run() -> None:
        try:
            stream_logs(poll=TRAINING_POLL_INTERVAL_SECONDS)
        except Exception:  # pylint: disable=broad-exception-caught
            return

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    return thread


def _wait_for_training_job(
    settings: TrainingSettings,
    region: str,
    submitted: SubmittedJob,
    console: Console,
    *,
    on_poll: Callable[[JobOutcome], None] | None = None,
) -> JobOutcome:
    """Poll SDK TrainingJob status with bounded timeout and SDK log streaming."""
    job = submitted.training_job
    if job is None:
        job = get_training_job(
            submitted.job_name,
            session=boto3.Session(region_name=region),
            region=region,
        )
    # pyrefly: ignore[explicit-any-use, unused-call-result]
    _start_log_streamer(submitted.trainer)
    # pyrefly: ignore[implicit-bool]
    max_wait_seconds = settings.max_wait or (
        settings.max_run + DEFAULT_MAX_WAIT_PADDING_SECONDS
    )
    max_polls = max(
        1,
        math.ceil(max_wait_seconds / TRAINING_POLL_INTERVAL_SECONDS) + 1,
    )
    return wait_for_job(
        job,
        console,
        poll_interval=TRAINING_POLL_INTERVAL_SECONDS,
        max_polls=max_polls,
        region=region,
        on_poll=on_poll,
    )


@app.command("train", context_settings=HELP_CONTEXT, epilog=TRAIN_EPILOG)
def train_command(
    backend: Annotated[
        TrainingBackend | None,
        typer.Option(
            "--backend",
            metavar="BACKEND",
            help=(
                "SageMaker training backend: model-trainer (custom Spot job, "
                "arbitrary HF model, optional GGUF export) or sft-trainer "
                "(documented managed SageMaker SFT).\n"
                "[dim]default: model-trainer[/dim]"
            ),
            rich_help_panel="Backend & model",
        ),
    ] = None,
    base_model: Annotated[
        str | None,
        typer.Option(
            "--base-model",
            metavar="REPO_ID",
            help=(
                "Model identifier. model-trainer: Hugging Face repo ID "
                "(default: Janat96/guardian-qwen-latin). sft-trainer: SageMaker "
                "Hub model ID or model-package ARN (pass explicitly).\n"
                "[dim]default: Janat96/guardian-qwen-latin for model-trainer[/dim]"
            ),
            rich_help_panel="Backend & model",
        ),
    ] = None,
    output_repo: Annotated[
        str | None,
        typer.Option(
            "--output-repo",
            metavar="REPO_ID",
            help=(
                "Hugging Face output model repo (model-trainer only).\n"
                "[dim]default: Janat96/guardian-qwen-latin-sft[/dim]"
            ),
            rich_help_panel="Backend & model",
        ),
    ] = None,
    output_revision: Annotated[
        str | None,
        typer.Option(
            "--output-revision",
            metavar="BRANCH",
            help=(
                "New Hugging Face branch name to upload artifacts to (never main; "
                "model-trainer only).\n[dim]default: runs/<job-name>[/dim]"
            ),
            rich_help_panel="Backend & model",
        ),
    ] = None,
    epochs: Annotated[
        int | None,
        typer.Option(
            "--epochs",
            metavar="N",
            help="Training epochs.\n[dim]default: 1[/dim]",
            rich_help_panel="Backend & model",
        ),
    ] = None,
    learning_rate: Annotated[
        float | None,
        typer.Option(
            "--lr",
            metavar="LR",
            help="Learning rate.\n[dim]default: 2e-05[/dim]",
            rich_help_panel="Backend & model",
        ),
    ] = None,
    batch_size: Annotated[
        int | None,
        typer.Option(
            "--batch-size",
            metavar="N",
            help="Per-device batch size.\n[dim]default: 4[/dim]",
            rich_help_panel="Backend & model",
        ),
    ] = None,
    max_seq_length: Annotated[
        int | None,
        typer.Option(
            "--max-seq-length",
            metavar="TOKENS",
            help="Maximum sequence length.\n[dim]default: 1536[/dim]",
            rich_help_panel="Backend & model",
        ),
    ] = None,
    completion_only: Annotated[
        bool | None,
        typer.Option(
            "--completion-only/--no-completion-only",
            metavar="FLAG",
            help=(
                "Mask loss to assistant completion tokens only (model-trainer).\n"
                "[dim]default: true[/dim]"
            ),
            rich_help_panel="Backend & model",
        ),
    ] = None,
    use_liger_kernel: Annotated[
        bool | None,
        typer.Option(
            "--use-liger-kernel/--no-use-liger-kernel",
            metavar="FLAG",
            help=(
                "Enable Liger fused Triton kernels via TrainingArguments "
                "(model-trainer GPU).\n[dim]default: true[/dim]"
            ),
            rich_help_panel="Backend & model",
        ),
    ] = None,
    gradient_checkpointing: Annotated[
        bool | None,
        typer.Option(
            "--gradient-checkpointing/--no-gradient-checkpointing",
            metavar="FLAG",
            help=(
                "Recompute activations during backward pass to reduce VRAM "
                "(model-trainer GPU).\n[dim]default: false[/dim]"
            ),
            rich_help_panel="Backend & model",
        ),
    ] = None,
    gradient_accumulation_steps: Annotated[
        int | None,
        typer.Option(
            "--gradient-accumulation-steps",
            metavar="N",
            help=(
                "Optimizer steps to accumulate before weight update "
                "(model-trainer).\n[dim]default: 1[/dim]"
            ),
            rich_help_panel="Backend & model",
        ),
    ] = None,
    save_steps: Annotated[
        int | None,
        typer.Option(
            "--save-steps",
            metavar="N",
            help=(
                "Checkpoint save interval in optimizer steps "
                "(model-trainer).\n[dim]default: 1000[/dim]"
            ),
            rich_help_panel="Backend & model",
        ),
    ] = None,
    dataloader_num_workers: Annotated[
        int | None,
        typer.Option(
            "--dataloader-num-workers",
            metavar="N",
            help=(
                "PyTorch DataLoader worker processes on GPU "
                "(model-trainer).\n[dim]default: 2[/dim]"
            ),
            rich_help_panel="Backend & model",
        ),
    ] = None,
    dataset: Annotated[
        str | None,
        typer.Option(
            "--dataset",
            "-d",
            metavar="REPO_ID",
            help=(
                "Hugging Face dataset repo id (train split only).\n"
                "[dim]default: Janat96/guardian-dataset-english[/dim]"
            ),
            rich_help_panel="Training data",
        ),
    ] = None,
    dataset_s3_uri: Annotated[
        str | None,
        typer.Option(
            "--dataset-s3-uri",
            metavar="S3_URI",
            help=(
                "Reuse an existing S3 JSONL dataset object (s3://<bucket>/<key>.jsonl) "
                "and skip local export/upload.\n[dim]default: export from HF[/dim]"
            ),
            rich_help_panel="Training data",
        ),
    ] = None,
    max_rows: Annotated[
        int | None,
        typer.Option(
            "--max-rows",
            metavar="N",
            help=(
                "Deterministic balanced subset size; 0 exports all rows.\n"
                "[dim]default: 5000[/dim]"
            ),
            rich_help_panel="Training data",
        ),
    ] = None,
    seed: Annotated[
        int | None,
        typer.Option(
            "--seed",
            metavar="SEED",
            help="Sampling seed for --max-rows.\n[dim]default: 2026[/dim]",
            rich_help_panel="Training data",
        ),
    ] = None,
    instance_type: Annotated[
        str | None,
        typer.Option(
            "--instance-type",
            metavar="TYPE",
            help="SageMaker instance type.\n[dim]default: ml.g5.xlarge[/dim]",
            rich_help_panel="Compute & cost",
        ),
    ] = None,
    spot: Annotated[
        bool | None,
        typer.Option(
            "--spot/--no-spot",
            metavar="FLAG",
            help=(
                "Use SageMaker managed Spot training for model-trainer; "
                "pass --no-spot for on-demand instances.\n"
                "[dim]default: true[/dim]"
            ),
            rich_help_panel="Compute & cost",
        ),
    ] = None,
    role_arn: Annotated[
        str | None,
        typer.Option(
            "--role-arn",
            "--sagemaker-role-arn",
            metavar="ARN",
            help=("SageMaker execution role ARN (env: GUARDIAN_SAGEMAKER_ROLE_ARN)."),
            rich_help_panel="Compute & cost",
        ),
    ] = None,
    region: Annotated[
        str | None,
        typer.Option(
            "--region",
            metavar="REGION",
            help="AWS region (env: GUARDIAN_REGION).",
            rich_help_panel="Compute & cost",
        ),
    ] = None,
    max_run: Annotated[
        int | None,
        typer.Option(
            "--max-run",
            metavar="SECONDS",
            help=(
                "Hard runtime limit in seconds (default: 1800 = 30 minutes).\n"
                "[dim]default: 1800[/dim]"
            ),
            rich_help_panel="Compute & cost",
        ),
    ] = None,
    max_wait: Annotated[
        int | None,
        typer.Option(
            "--max-wait",
            metavar="SECONDS",
            help=(
                "Runtime/wait limit in seconds; must exceed --max-run.\n"
                "[dim]default: max_run + 1800[/dim]"
            ),
            rich_help_panel="Compute & cost",
        ),
    ] = None,
    s3_bucket: Annotated[
        str | None,
        typer.Option(
            "--s3-bucket",
            metavar="BUCKET",
            help=(
                "S3 bucket for dataset/artifacts.\n"
                "[dim]default: sagemaker-<region>-<account>[/dim]"
            ),
            rich_help_panel="Compute & cost",
        ),
    ] = None,
    s3_prefix: Annotated[
        str | None,
        typer.Option(
            "--s3-prefix",
            metavar="PREFIX",
            help="S3 key prefix.\n[dim]default: guardian/training[/dim]",
            rich_help_panel="Compute & cost",
        ),
    ] = None,
    wait: Annotated[
        bool | None,
        typer.Option(
            "--wait/--no-wait",
            metavar="FLAG",
            help="Wait for the job to finish and print the summary.\n[dim]default: true[/dim]",
            rich_help_panel="Compute & cost",
        ),
    ] = None,
    export_gguf: Annotated[
        bool | None,
        typer.Option(
            "--export-gguf/--no-export-gguf",
            metavar="FLAG",
            help=(
                "Export GGUF after training (model-trainer only).\n"
                "[dim]default: false[/dim]"
            ),
            rich_help_panel="Compute & cost",
        ),
    ] = None,
    quant: Annotated[
        str | None,
        typer.Option(
            "--quant",
            metavar="QUANT",
            help=(
                "GGUF quantization when --export-gguf is enabled "
                "(Q4_0, Q4_K_M, Q5_K_M, Q8_0).\n[dim]default: Q4_K_M[/dim]"
            ),
            rich_help_panel="Compute & cost",
        ),
    ] = None,
    model_package_group: Annotated[
        str | None,
        typer.Option(
            "--model-package-group",
            metavar="NAME",
            help=(
                "SageMaker model package group (sft-trainer serverless).\n"
                "[dim]default: guardian-sft-models[/dim]"
            ),
            rich_help_panel="Compute & cost",
        ),
    ] = None,
    sft_compute: Annotated[
        Literal["serverless", "serverful"] | None,
        typer.Option(
            "--sft-compute",
            metavar="MODE",
            help=(
                "Managed SFT compute: serverless (v3 default) or serverful "
                "TrainingJobCompute (sft-trainer only).\n"
                "[dim]default: serverless[/dim]"
            ),
            rich_help_panel="Compute & cost",
        ),
    ] = None,
    sft_training_type: Annotated[
        Literal["lora", "full"] | None,
        typer.Option(
            "--sft-training-type",
            metavar="TYPE",
            help=(
                "Managed SFT training type: lora or full (sft-trainer only).\n"
                "[dim]default: lora[/dim]"
            ),
            rich_help_panel="Backend & model",
        ),
    ] = None,
    accept_eula: Annotated[
        bool | None,
        typer.Option(
            "--accept-eula/--no-accept-eula",
            metavar="FLAG",
            help=(
                "Accept the SageMaker Hub model EULA when required "
                "(sft-trainer only).\n[dim]default: false[/dim]"
            ),
            rich_help_panel="Backend & model",
        ),
    ] = None,
    mlflow_enabled: Annotated[
        bool | None,
        typer.Option(
            "--mlflow/--no-mlflow",
            metavar="FLAG",
            help="Log training runs to MLflow.\n[dim]default: true[/dim]",
            rich_help_panel="MLflow",
        ),
    ] = None,
    mlflow_tracking_uri: Annotated[
        str | None,
        typer.Option(
            "--mlflow-tracking-uri",
            metavar="URI",
            help=(
                "MLflow tracking URI (default: MLflow local store; for example "
                "http://127.0.0.1:5000)."
            ),
            rich_help_panel="MLflow",
        ),
    ] = None,
    mlflow_experiment: Annotated[
        str | None,
        typer.Option(
            "--mlflow-experiment",
            metavar="NAME",
            help="MLflow experiment name for training runs (default: guardian-train).",
            rich_help_panel="MLflow",
        ),
    ] = None,
    yes: Annotated[
        bool,
        typer.Option(
            "--yes",
            "-y",
            metavar="FLAG",
            help=(
                "Skip the confirmation prompt; the preview and banner still "
                "print before submission."
            ),
            rich_help_panel="Interaction",
        ),
    ] = False,
    no_input: Annotated[
        bool,
        typer.Option(
            "--no-input",
            metavar="FLAG",
            help="Disable interactive prompts (requires --yes to submit).",
            rich_help_panel="Interaction",
        ),
    ] = False,
    dry_run: Annotated[
        bool,
        typer.Option(
            "--dry-run",
            metavar="FLAG",
            help="Print the preview and banner, then exit without AWS/HF writes.",
            rich_help_panel="Interaction",
        ),
    ] = False,
    help_: Annotated[
        bool,
        typer.Option(
            "--help",
            "-h",
            metavar="FLAG",
            callback=_help_callback,
            is_eager=True,
            expose_value=False,
            help="Show this message and exit.",
            rich_help_panel="Utility",
        ),
    ] = False,
) -> None:
    """Submit custom Spot/on-demand training or documented managed SageMaker SFT."""
    stdout_console = _make_training_console()
    stderr_console = _make_training_console(stderr=True)
    _configure_logging(stderr_console)

    try:
        settings = merge_training_settings(
            TrainingSettings(),
            {
                "backend": backend,
                "base_model": base_model,
                "output_repo": output_repo,
                "output_revision": output_revision,
                "epochs": epochs,
                "learning_rate": learning_rate,
                "batch_size": batch_size,
                "gradient_accumulation_steps": gradient_accumulation_steps,
                "max_seq_length": max_seq_length,
                "completion_only": completion_only,
                "use_liger_kernel": use_liger_kernel,
                "gradient_checkpointing": gradient_checkpointing,
                "save_steps": save_steps,
                "dataloader_num_workers": dataloader_num_workers,
                "dataset": dataset,
                "dataset_s3_uri": dataset_s3_uri,
                "max_rows": max_rows,
                "seed": seed,
                "instance_type": instance_type,
                "spot": spot,
                "sagemaker_role_arn": role_arn,
                "region": region,
                "max_run": max_run,
                "max_wait": max_wait,
                "s3_bucket": s3_bucket,
                "s3_prefix": s3_prefix,
                "wait": wait,
                "export_gguf": export_gguf,
                "quant": quant,
                "model_package_group": model_package_group,
                "sft_compute": sft_compute,
                "sft_training_type": sft_training_type,
                "accept_eula": accept_eula,
                "mlflow_enabled": mlflow_enabled,
                "mlflow_tracking_uri": mlflow_tracking_uri,
                "mlflow_experiment": mlflow_experiment,
            },
        )
    except ValidationError as exc:
        render_error(stderr_console, format_exception(exc))
        raise typer.Exit(2) from exc

    try:
        validate_backend_constraints(settings)
        token = resolve_hf_token(settings)
        aws = resolve_aws_identity(settings)
        # pyrefly: ignore[unused-call-result]
        validate_sagemaker_role(settings)
        validate_hf_access(settings, token)
        s3_dataset_bytes = verify_dataset_s3_uri(settings, aws)

        with tempfile.TemporaryDirectory(prefix="guardian-train-") as tmp:
            plan = (
                build_training_plan(
                    settings, aws, Path(tmp), s3_dataset_bytes=s3_dataset_bytes
                )
                if settings.dataset_s3_uri is not None
                else build_training_plan(settings, aws, Path(tmp))
            )
            render_training_preview(stdout_console, plan.preview)
            render_training_confirmation_banner(stdout_console)

            if dry_run:
                stdout_console.print(
                    "[dim]Dry run: no AWS resources were submitted.[/dim]"
                )
                return
            if not yes:
                if no_input:
                    render_error(
                        stderr_console,
                        "training submission requires --yes with --no-input",
                    )
                    raise typer.Exit(2)
                if not typer.confirm(
                    "Submit this SageMaker training job to AWS?",
                    default=False,
                ):
                    stdout_console.print("Guardian training cancelled.")
                    return

            submitted = _submit_training_plan(settings, aws, plan, token)
            job_name = submitted.job_name
            job_url = console_job_url(aws.region, job_name)
            training_preview = plan.preview

        stdout_console.print(f"Submitted SageMaker training job: {job_name}")
        render_job_link(stdout_console, job_url)

        tracking = GuardianTracking.from_training_settings(settings)
        training_run = tracking.find_training_run(job_name)
        run_tags = build_training_run_tags(settings, training_preview, job_name)
        run_params = build_training_run_params(settings, training_preview)
        if training_run is None:
            training_run = tracking.start_training_run(
                run_name=job_name,
                params=run_params,
                tags=run_tags,
            )
        else:
            tracking.update_training_run(training_run, tags=run_tags)

        if not settings.wait:
            tracking.update_training_run(
                training_run,
                tags={"guardian.training_status": "submitted_unmonitored"},
            )
            return

        outcome = _wait_for_training_job(
            settings,
            aws.region,
            submitted,
            stdout_console,
            on_poll=lambda polled: tracking.update_training_run(
                training_run,
                tags=outcome_tags(polled),
                metrics=outcome_metrics(polled),
            ),
        )
        tracking.finish_training_run(
            training_run,
            status=terminal_run_status(outcome),
            tags=outcome_tags(outcome),
            metrics=outcome_metrics(outcome),
        )
        if outcome.status == "Completed":
            model_request = build_model_version_request(
                settings, training_preview, outcome
            )
            if model_request is not None:
                tracking.register_model_version(**model_request)
        backend = settings.backend
        match backend:
            case TrainingBackend.MODEL_TRAINER:
                summary_output_repo: str | None = settings.output_repo
                summary_quant: str | None = settings.quant
                summary_output_revision: str | None = (
                    training_preview.output_revision
                )
            case TrainingBackend.SFT_TRAINER:
                summary_output_repo = None
                summary_quant = None
                summary_output_revision = None
            case _:
                assert_never(backend)
        render_training_summary(
            stdout_console,
            outcome,
            max_run_seconds=settings.max_run,
            backend=backend,
            output_repo=summary_output_repo,
            quant=summary_quant,
            model_package_arn=outcome.output_model_package_arn or None,
            output_revision=summary_output_revision,
        )
        if outcome.status != "Completed":
            raise typer.Exit(2)
    except typer.Exit:
        raise
    except (
        BotoCoreError,
        ClientError,
        HFValidationError,
        HfHubHTTPError,
        OSError,
        RuntimeError,
        ValueError,
    ) as exc:
        render_error(stderr_console, format_exception(exc))
        raise typer.Exit(2) from exc


def main() -> None:
    """Console-script entry point."""
    app()
