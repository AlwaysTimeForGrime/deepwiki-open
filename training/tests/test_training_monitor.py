"""Contract tests for SDK TrainingJob-based monitoring."""

from __future__ import annotations

import pytest
from botocore.exceptions import ClientError
from rich.console import Console
from sagemaker.core.resources import TrainingJob

from boundary import BoundaryBotoSession, training_job_response
from cerberus_training.training.diagnostics import DiagnosticError
from cerberus_training.training.monitor import (
    JobOutcome,
    console_job_url,
    get_training_job,
    outcome_from_job,
    refresh_job,
    wait_for_job,
)


def test_console_job_url() -> None:
    url = console_job_url("us-east-1", "my-job")
    assert url == (
        "https://us-east-1.console.aws.amazon.com/sagemaker/home"
        "?region=us-east-1#/jobs/my-job"
    )


def test_get_and_refresh_training_job_uses_real_sdk_resource() -> None:
    boundary = BoundaryBotoSession()
    boundary.add_response(
        "sagemaker",
        "DescribeTrainingJob",
        training_job_response(
            name="job-1",
            status="InProgress",
            secondary_status="Training",
            training_seconds=30,
            billable_seconds=20,
            output_model_package_arn="arn:aws:sagemaker:us-east-1:123456789012:model-package/grp/1",
        ),
    )
    job = get_training_job("job-1", session=boundary, region="us-east-1")
    assert isinstance(job, TrainingJob)
    outcome = outcome_from_job(job)
    assert outcome == JobOutcome(
        job_name="job-1",
        status="InProgress",
        billable_seconds=20,
        training_seconds=30,
        failure_reason="",
        output_model_package_arn=(
            "arn:aws:sagemaker:us-east-1:123456789012:model-package/grp/1"
        ),
    )
    boundary.add_response(
        "sagemaker",
        "DescribeTrainingJob",
        training_job_response(name="job-1", status="Completed"),
    )
    refreshed = refresh_job(job, region="us-east-1")
    assert refreshed.status == "Completed"
    assert len(boundary.calls_to("sagemaker", "DescribeTrainingJob")) == 2


def test_wait_for_job_polls_until_terminal_with_sdk_refresh_and_callback() -> None:
    boundary = BoundaryBotoSession()
    statuses = iter(
        [
            training_job_response(name="job-2", status="InProgress", secondary_status="Training"),
            training_job_response(
                name="job-2",
                status="Failed",
                secondary_status="Failed",
                failure_reason="MaxRuntimeExceeded",
                training_seconds=1800,
                billable_seconds=1700,
            ),
        ]
    )
    boundary.add_response("sagemaker", "DescribeTrainingJob", lambda _params: next(statuses))
    job = get_training_job("job-2", session=boundary, region="us-east-1")
    # The initial get consumed the first response; give the first refresh a new InProgress response.
    responses = iter(
        [
            training_job_response(name="job-2", status="InProgress", secondary_status="Training"),
            training_job_response(
                name="job-2",
                status="Failed",
                secondary_status="Failed",
                failure_reason="MaxRuntimeExceeded",
                training_seconds=1800,
                billable_seconds=1700,
            ),
        ]
    )
    boundary.add_response("sagemaker", "DescribeTrainingJob", lambda _params: next(responses))
    seen: list[JobOutcome] = []
    sleeps: list[float] = []
    console = Console(record=True, width=120)

    outcome = wait_for_job(
        job,
        console,
        poll_interval=5,
        sleep=sleeps.append,
        max_polls=5,
        region="us-east-1",
        on_poll=seen.append,
    )

    assert outcome.status == "Failed"
    assert outcome.failure_reason == "MaxRuntimeExceeded"
    assert outcome.billable_seconds == 1700
    assert [item.status for item in seen] == ["InProgress", "Failed"]
    assert sleeps == [5]
    text = console.export_text()
    assert "training job job-2: InProgress" in text
    assert "training job job-2: Failed" in text


def test_wait_for_job_timeout_raises() -> None:
    boundary = BoundaryBotoSession()
    boundary.add_response(
        "sagemaker",
        "DescribeTrainingJob",
        training_job_response(name="job-timeout", status="InProgress"),
    )
    job = get_training_job("job-timeout", session=boundary, region="us-east-1")
    with pytest.raises(TimeoutError, match="job-timeout"):
        wait_for_job(
            job,
            Console(record=True),
            poll_interval=0,
            sleep=lambda _seconds: None,
            max_polls=2,
            region="us-east-1",
        )


def test_get_training_job_wraps_client_error_with_diagnostic_context() -> None:
    boundary = BoundaryBotoSession()

    def fail(_params):
        raise ClientError(
            {
                "Error": {"Code": "AccessDeniedException", "Message": "denied"},
                "ResponseMetadata": {
                    "RequestId": "req-77",
                    "HTTPStatusCode": 400,
                },
            },
            "DescribeTrainingJob",
        )

    boundary.add_response("sagemaker", "DescribeTrainingJob", fail)
    with pytest.raises(DiagnosticError) as excinfo:
        get_training_job("missing-job", session=boundary, region="us-east-1")
    diagnostic = excinfo.value.diagnostic
    assert diagnostic.context["error_code"] == "AccessDeniedException"
    assert diagnostic.context["request_id"] == "req-77"
    assert diagnostic.context["training_job_name"] == "missing-job"
    assert any("IAM" in hint for hint in diagnostic.hints)
