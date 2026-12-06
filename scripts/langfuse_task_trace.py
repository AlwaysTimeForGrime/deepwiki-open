#!/usr/bin/env python
"""Run one local command and record a metadata-only Langfuse task trace."""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from time import perf_counter_ns
from urllib.parse import urlsplit
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
_TASK_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
_TASK_CATEGORIES = (
    "api-change",
    "docs-only",
    "repository-tool",
    "benchmark",
    "mixed-remediation",
)
_PHASES = ("map", "implement", "verify", "openwiki-refresh")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Run a command and send only its category, phase, duration, "
            "and outcome to Langfuse."
        )
    )
    parser.add_argument(
        "--task-id",
        help="Non-identifying ID used to group invocations in one Langfuse session.",
    )
    parser.add_argument("--task-category", choices=_TASK_CATEGORIES, required=True)
    parser.add_argument("--phase", choices=_PHASES, required=True)
    parser.add_argument(
        "command", nargs=argparse.REMAINDER, help="Command to run after --."
    )
    return parser


def _configure_langfuse_environment() -> None:
    configured_urls = [
        value
        for value in (
            os.environ.get("LANGFUSE_BASE_URL"),
            os.environ.get("LANGFUSE_HOST"),
        )
        if value
    ]
    if not configured_urls:
        configured_urls = ["http://localhost:3000"]
        os.environ["LANGFUSE_BASE_URL"] = configured_urls[0]

    local_hosts = {"localhost", "127.0.0.1", "::1"}
    if all(urlsplit(value).hostname in local_hosts for value in configured_urls):
        os.environ.setdefault("LANGFUSE_PUBLIC_KEY", "pk-lf-local")
        os.environ.setdefault("LANGFUSE_SECRET_KEY", "sk-lf-local")


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    if not command:
        parser.error("provide a command after --")

    task_id = args.task_id or uuid4().hex
    if not _TASK_ID_RE.fullmatch(task_id):
        parser.error(
            "--task-id must be a 1-64 character ID using letters, digits, "
            "hyphens, or underscores"
        )

    _configure_langfuse_environment()
    from langfuse import get_client, propagate_attributes

    langfuse = get_client()
    started_at_utc = datetime.now(UTC).isoformat()
    exit_code = 127
    duration_ms = 0.0
    outcome = "failed"
    trace_id = ""

    with (
        propagate_attributes(session_id=task_id),
        langfuse.start_as_current_observation(
            as_type="span",
            name="measure-repository-command",
            input={"task_category": args.task_category, "phase": args.phase},
            metadata={
                "schema_version": 1,
                "task_category": args.task_category,
                "phase": args.phase,
            },
        ) as task_span,
    ):
        trace_id = langfuse.get_current_trace_id()
        with langfuse.start_as_current_observation(
            as_type="tool",
            name="run-local-command",
            input={"tool_class": "shell"},
        ) as command_span:
            command_started_ns = perf_counter_ns()
            try:
                result = subprocess.run(command, cwd=ROOT, check=False)
                exit_code = result.returncode
            except OSError as exc:
                print(f"Could not start local command: {exc}", file=sys.stderr)
            duration_ms = round(
                (perf_counter_ns() - command_started_ns) / 1_000_000, 3
            )
            outcome = "success" if exit_code == 0 else "failed"
            update = {
                "output": {"exit_code": exit_code, "outcome": outcome},
                "metadata": {
                    "tool_class": "shell",
                    "started_at_utc": started_at_utc,
                    "duration_ms": duration_ms,
                    "call_count": 1,
                    "tool_errors": int(exit_code != 0),
                },
            }
            if exit_code != 0:
                update.update(level="ERROR", status_message="command failed")
            command_span.update(**update)
        task_span.update(
            output={"outcome": outcome, "duration_ms": duration_ms},
            metadata={"started_at_utc": started_at_utc},
        )

    langfuse.flush()
    print(f"Langfuse trace: {trace_id}")
    return exit_code



if __name__ == "__main__":
    raise SystemExit(main())
