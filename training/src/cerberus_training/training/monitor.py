"""SageMaker training job monitoring using the official SDK TrainingJob resource."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from botocore.exceptions import BotoCoreError, ClientError
from rich.console import Console
from sagemaker.core.resources import TrainingJob

from cerberus_training.training.diagnostics import (
    Diagnostic,
    DiagnosticError,
    client_error_diagnostic,
)

TERMINAL_STATUSES = frozenset({"Completed", "Failed", "Stopped"})
DEFAULT_MAX_POLLS = 10_000


@dataclass(frozen=True)
class JobOutcome:
    """Parsed state of a SageMaker training job."""

    job_name: str
    status: str
    billable_seconds: int
    training_seconds: int
    failure_reason: str
    output_model_package_arn: str = ""


def console_job_url(region: str, job_name: str) -> str:
    """Return the SageMaker console URL for one training job."""
    return (
        f"https://{region}.console.aws.amazon.com/sagemaker/home"
        f"?region={region}#/jobs/{job_name}"
    )


def _safe_value(value: object, default: object = None) -> object:
    if value is None:
        return default
    if type(value).__name__ == "Unassigned":
        return default
    return value


def _safe_int(value: object) -> int:
    raw = _safe_value(value, 0)
    try:
        # pyrefly: ignore[bad-argument-type]
        return int(raw)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 0


# pyrefly: ignore[explicit-any]
def outcome_from_job(job: Any) -> JobOutcome:
    """Convert a real SageMaker TrainingJob resource into a JobOutcome."""
    return JobOutcome(
        job_name=str(
            # pyrefly: ignore[explicit-any-use]
            _safe_value(getattr(job, "training_job_name", None), "")
        ),
        # pyrefly: ignore[explicit-any-use]
        status=str(_safe_value(getattr(job, "training_job_status", None), "")),
        billable_seconds=_safe_int(
            # pyrefly: ignore[explicit-any-use]
            getattr(job, "billable_time_in_seconds", 0)
        ),
        training_seconds=_safe_int(
            # pyrefly: ignore[explicit-any-use]
            getattr(job, "training_time_in_seconds", 0)
        ),
        failure_reason=str(
            # pyrefly: ignore[explicit-any-use]
            _safe_value(getattr(job, "failure_reason", None), "")
        ),
        output_model_package_arn=str(
            _safe_value(
                # pyrefly: ignore[explicit-any-use]
                getattr(job, "output_model_package_arn", None),
                "",
            )
        ),
    )


def get_training_job(
    job_name: str,
    *,
    # pyrefly: ignore[explicit-any]
    session: Any | None = None,
    region: str | None = None,
) -> TrainingJob:
    """Fetch a TrainingJob via the official SDK resource API."""
    try:
        # pyrefly: ignore[partially-unknown-type]
        job = TrainingJob.get(
            training_job_name=job_name,
            session=session,
            region=region,
        )
    except ClientError as exc:
        raise client_error_diagnostic(
            exc,
            operation="sagemaker:DescribeTrainingJob",
            service="sagemaker",
            region=region,
            context={"training_job_name": job_name},
            hints=(
                "Verify the job name and region and that caller can describe training jobs.",
            ),
        ) from exc
    except BotoCoreError as exc:
        raise DiagnosticError(
            Diagnostic(
                summary="Unable to fetch SageMaker training job",
                field="training_job_name",
                value=job_name,
                expected="an existing SageMaker training job in the selected region",
                reason=f"{type(exc).__name__}: {exc}",
                hints=(
                    "Check AWS credentials, region, and network access.",
                ),
            )
        ) from exc
    if job is None:
        raise DiagnosticError(
            Diagnostic(
                summary="SageMaker training job not found",
                field="training_job_name",
                value=job_name,
                expected="an existing SageMaker training job in the selected region",
                hints=("Verify --region and the job name.",),
            )
        )
    return job


# pyrefly: ignore[explicit-any]
def refresh_job(job: Any, *, region: str | None = None) -> JobOutcome:
    """Refresh a TrainingJob resource and return its parsed outcome."""
    try:
        # pyrefly: ignore[explicit-any-use]
        refreshed = job.refresh()
    except ClientError as exc:
        raise client_error_diagnostic(
            exc,
            operation="sagemaker:DescribeTrainingJob",
            service="sagemaker",
            region=region,
            context={
                # pyrefly: ignore[explicit-any-use]
                "training_job_name": getattr(job, "training_job_name", None),
            },
            hints=(
                "Verify the job still exists and caller can describe training jobs.",
            ),
        ) from exc
    except BotoCoreError as exc:
        raise DiagnosticError(
            Diagnostic(
                summary="Unable to refresh SageMaker training job",
                # pyrefly: ignore[explicit-any-use]
                value=getattr(job, "training_job_name", None),
                reason=f"{type(exc).__name__}: {exc}",
                hints=(
                    "Check AWS credentials, region, and network access.",
                ),
            )
        ) from exc
    # pyrefly: ignore[explicit-any-use]
    return outcome_from_job(refreshed if refreshed is not None else job)


def wait_for_job(
    # pyrefly: ignore[explicit-any]
    job: Any,
    console: Console,
    *,
    poll_interval: float = 10.0,
    sleep: Callable[[float], None] = time.sleep,
    max_polls: int = DEFAULT_MAX_POLLS,
    region: str | None = None,
    on_poll: Callable[[JobOutcome], None] | None = None,
) -> JobOutcome:
    """Poll a real SageMaker TrainingJob resource until terminal status."""
    for attempt in range(1, max(1, max_polls) + 1):
        # pyrefly: ignore[explicit-any-use]
        outcome = refresh_job(job, region=region)
        console.print(f"training job {outcome.job_name}: {outcome.status}")
        if on_poll is not None:
            try:
                on_poll(outcome)
            except Exception:  # pylint: disable=broad-exception-caught
                pass
        if outcome.status in TERMINAL_STATUSES:
            return outcome
        if attempt >= max_polls:
            break
        sleep(poll_interval)
    raise TimeoutError(
        # pyrefly: ignore[unbound-name]
        f"training job {outcome.job_name if 'outcome' in locals() else ''} "
        f"did not reach a terminal status after {max_polls} polls"
    )
