"""Offline CLI contract tests for `guardian-eval train`.

AWS calls run through real boto3/SageMaker SDK clients with botocore-boundary
responses; Hugging Face calls run through real HfApi over httpx2.MockTransport.
Only dataset loading/export and image lookup are stubbed for deterministic speed.
"""

from __future__ import annotations

import os
from pathlib import Path

import boto3
import pytest
from botocore.exceptions import ClientError
from typer.testing import CliRunner

from boundary import (
    BoundaryBotoSession,
    HfHttpBoundary,
    hub_model_response,
    training_job_response,
)
from cerberus_training.cli import app
from cerberus_training.export import ExportStats
from cerberus_training.training import dataset as dataset_module
from cerberus_training.training import plan as plan_module
from cerberus_training.training.config import (
    AWS_PREVIEW_BANNER,
    TrainingSettings,
    merge_training_settings,
)

runner = CliRunner()

TOKEN = "hf_super_secret_raw_token"
ROLE_ARN = "arn:aws:iam::123456789012:role/SageMakerRole"
HUB_MODEL = "huggingface-llm-qwen2-5-7b-instruct"
PAYLOAD = '{"messages": [{"role": "user", "content": "hi"}]}\n'


class FakeDataset:
    def __init__(self) -> None:
        self.rows = [
            {"label": "approve", "text": "user text", "rationale": "Routine work."},
            {"label": "deny", "text": "other text", "rationale": "Unsafe action."},
        ]

    def __len__(self) -> int:
        return len(self.rows)

    def __getitem__(self, index: int) -> dict[str, str]:
        return self.rows[index]


class TrainCliHarness:
    def __init__(self, sessions: list[BoundaryBotoSession], shared_responses: dict) -> None:
        self.sessions = sessions
        self.responses = shared_responses
        self.dataset_loads: list[tuple[str, str]] = []
        self.exports: list[dict[str, object]] = []
        self.image_calls: list[tuple[str, str]] = []

    @property
    def operations(self) -> list[tuple[str, str]]:
        return [
            (service, operation)
            for session in self.sessions
            for service, operation in session.operations()
        ]

    def all_calls_to(self, service: str, operation: str) -> list[dict[str, object]]:
        return [
            params
            for session in self.sessions
            for params in session.calls_to(service, operation)
        ]

    def all_requests_to(self, service: str, operation: str) -> list[dict]:
        return [
            request
            for session in self.sessions
            for request in session.requests_to(service, operation)
        ]


@pytest.fixture
def train_cli(monkeypatch: pytest.MonkeyPatch):
    for key in list(os.environ):
        if key.startswith("GUARDIAN_") or key == "HF_TOKEN":
            monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("HF_TOKEN", TOKEN)
    monkeypatch.setenv("GUARDIAN_MLFLOW_ENABLED", "false")

    sessions: list[BoundaryBotoSession] = []
    shared_responses: dict[tuple[str, str], object] = {}

    def boundary_session(*args, **kwargs):
        region = kwargs.get("region_name")
        if region is None and args:
            region = args[0]
        session = BoundaryBotoSession(
            region_name=region or "us-east-1",
            responses=shared_responses,
        )
        sessions.append(session)
        return session

    harness = TrainCliHarness(sessions, shared_responses)

    def fake_load(dataset_id: str, split: str) -> FakeDataset:
        harness.dataset_loads.append((dataset_id, split))
        if split != "train":
            raise AssertionError(f"unexpected split loaded: {split}")
        return FakeDataset()

    def fake_export(dataset, *, output, fmt, split, max_rows, seed):
        del dataset
        harness.exports.append(
            {
                "output": output,
                "fmt": fmt,
                "split": split,
                "max_rows": max_rows,
                "seed": seed,
            }
        )
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(PAYLOAD, encoding="utf-8", newline="\n")
        return ExportStats(
            rows_written=2,
            skipped_invalid=0,
            total_rows=2,
            output=output,
            format=fmt,
            split=split,
            approve_count=1,
            deny_count=1,
        )

    def fake_image(region: str, instance_type: str) -> str:
        harness.image_calls.append((region, instance_type))
        return "123456789012.dkr.ecr.us-east-1.amazonaws.com/hf-training:latest"

    monkeypatch.setattr(dataset_module, "load_training_dataset", fake_load)
    monkeypatch.setattr(dataset_module, "export_training_dataset", fake_export)
    monkeypatch.setattr(plan_module, "resolve_training_image", fake_image)
    monkeypatch.setattr(boto3, "Session", boundary_session)
    monkeypatch.setattr("cerberus_training.cli._start_log_streamer", lambda _trainer: None)

    hf = HfHttpBoundary(role="write")
    hf.__enter__()
    harness.hf = hf  # type: ignore[attr-defined]
    try:
        yield harness
    finally:
        hf.__exit__(None, None, None)


def base_args() -> list[str]:
    return ["train", "--role-arn", ROLE_ARN, "--region", "us-east-1"]


def assert_no_writes(harness: TrainCliHarness) -> None:
    assert harness.operations.count(("sagemaker", "CreateTrainingJob")) == 0
    assert harness.operations.count(("sagemaker", "CreateModelPackageGroup")) == 0
    assert harness.operations.count(("s3", "PutObject")) == 0
    assert not any(
        method == "POST" and path == "/api/repos/create"
        for method, path in harness.hf.calls
    )


def test_train_help_lists_options_examples_and_cost_notes() -> None:
    for flag in ("-h", "--help"):
        result = runner.invoke(app, ["train", flag])
        assert result.exit_code == 0, result.output
        for expected in (
            "--backend",
            "--base-model",
            "--dataset",
            "--output-repo",
            "--epochs",
            "--lr",
            "--batch-size",
            "--max-seq-length",
            "--completion-only",
            "--max-rows",
            "--seed",
            "--instance-type",
            "--spot",
            "--no-spot",
            "--role-arn",
            "--region",
            "--max-run",
            "--max-wait",
            "--s3-bucket",
            "--s3-prefix",
            "--wait",
            "--export-gguf",
            "--quant",
            "--model-package-group",
            "--sft-compute",
            "--sft-training-type",
            "--accept-eula",
            "--yes",
            "--no-input",
            "--dry-run",
            "Spot",
            "1800",
            "30 minutes",
            "Examples",
        ):
            assert expected in result.output, expected


def test_train_model_trainer_dry_run_prints_preview_without_writes(train_cli) -> None:
    result = runner.invoke(app, [*base_args(), "--dry-run"])
    assert result.exit_code == 0, result.output
    output = result.output
    assert AWS_PREVIEW_BANNER in output
    assert "SageMaker training submission preview" in output
    assert "Base job name" in output
    assert "Spot" in output
    assert "True (default)" in output
    assert "custom-spot" in output
    assert "ml.g5.xlarge" in output
    assert "s3://sagemaker-us-east-1-123456789012/guardian/training/" in output
    assert "datasets/train.jsonl" in output
    assert "HF_TOKEN=<redacted>" in output
    assert "HF_HUB_DISABLE_TELEMETRY=1" in output
    assert TOKEN not in output
    assert "Dry run: no AWS resources were submitted." in output
    assert_no_writes(train_cli)


def test_train_model_trainer_no_spot_dry_run_and_submit(train_cli) -> None:
    dry = runner.invoke(app, [*base_args(), "--no-spot", "--dry-run"])
    assert dry.exit_code == 0, dry.output
    assert "False (on-demand)" in dry.output
    assert "custom-on-demand" in dry.output
    assert "(not used — on-demand)" in dry.output
    assert_no_writes(train_cli)

    result = runner.invoke(
        app,
        [*base_args(), "--no-spot", "--yes", "--no-wait", "--max-run", "600"],
    )
    assert result.exit_code == 0, result.output
    import json

    body = train_cli.all_requests_to("sagemaker", "CreateTrainingJob")[0]["body"]
    payload = json.loads(body.decode("utf-8"))
    assert payload.get("EnableManagedSpotTraining") is False
    assert payload["StoppingCondition"]["MaxRuntimeInSeconds"] == 600
    assert "MaxWaitTimeInSeconds" not in payload["StoppingCondition"]


def test_train_interactive_decline_cancels_without_writes(train_cli) -> None:
    result = runner.invoke(app, base_args(), input="n\n")
    assert result.exit_code == 0, result.output
    assert "Guardian training cancelled." in result.output
    assert_no_writes(train_cli)


def test_train_no_input_without_yes_exits_2_without_writes(train_cli) -> None:
    result = runner.invoke(app, [*base_args(), "--no-input"])
    assert result.exit_code == 2, result.output
    assert "requires --yes with --no-input" in result.output
    assert_no_writes(train_cli)


def test_train_model_trainer_yes_no_wait_submits_real_sdk_spot_request(train_cli) -> None:
    result = runner.invoke(
        app,
        [
            *base_args(),
            "--yes",
            "--no-wait",
            "--epochs",
            "2",
            "--max-run",
            "600",
            "--export-gguf",
            "--quant",
            "Q5_K_M",
        ],
    )
    assert result.exit_code == 0, result.output
    assert "Submitted SageMaker training job:" in result.output
    assert TOKEN not in result.output
    assert train_cli.dataset_loads == [
        ("Janat96/guardian-dataset-english", "train")
    ]
    assert len(train_cli.exports) == 1
    assert train_cli.exports[0]["max_rows"] == 5000
    assert train_cli.exports[0]["seed"] == 2026
    assert ("s3", "PutObject") in train_cli.operations
    assert ("sagemaker", "CreateTrainingJob") in train_cli.operations
    hf_posts = [
        (method, path)
        for method, path in train_cli.hf.calls
        if method == "POST" and path == "/api/repos/create"
    ]
    assert len(hf_posts) == 1
    body = train_cli.all_requests_to("sagemaker", "CreateTrainingJob")[0]["body"]
    import json

    payload = json.loads(body.decode("utf-8"))
    assert payload["EnableManagedSpotTraining"] is True
    assert payload["ResourceConfig"]["InstanceType"] == "ml.g5.xlarge"
    assert payload["HyperParameters"]["epochs"] == "2"
    assert payload["HyperParameters"]["output_revision"].startswith("runs/")
    assert payload["HyperParameters"]["gradient_accumulation_steps"] == "1"
    assert payload["HyperParameters"]["use_liger_kernel"] == "true"
    assert payload["HyperParameters"]["gradient_checkpointing"] == "false"
    assert payload["HyperParameters"]["save_steps"] == "1000"
    assert payload["HyperParameters"]["dataloader_num_workers"] == "2"
    assert payload["HyperParameters"]["export_gguf"] == "true"
    assert payload["HyperParameters"]["quant"] == "Q5_K_M"
    assert payload["StoppingCondition"]["MaxRuntimeInSeconds"] == 600
    assert payload["StoppingCondition"]["MaxWaitTimeInSeconds"] == 2400
    assert "SageMaker training summary" not in result.output


def test_train_sft_yes_no_wait_uses_documented_serverless_request(train_cli) -> None:
    result = runner.invoke(
        app,
        [
            *base_args(),
            "--backend",
            "sft-trainer",
            "--base-model",
            HUB_MODEL,
            "--yes",
            "--no-wait",
        ],
    )
    assert result.exit_code == 0, result.output
    assert "sft-trainer" in result.output
    assert not any(
        method == "POST" and path == "/api/repos/create"
        for method, path in train_cli.hf.calls
    )
    body = train_cli.all_requests_to("sagemaker", "CreateTrainingJob")[0]["body"]
    import json

    payload = json.loads(body.decode("utf-8"))
    assert "ServerlessJobConfig" in payload
    assert payload["ServerlessJobConfig"]["CustomizationTechnique"] == "SFT"
    assert payload["ServerlessJobConfig"]["Peft"] == "LORA"
    assert payload["ServerlessJobConfig"]["SequenceLength"] == "2K"
    assert "EnableManagedSpotTraining" not in payload
    assert "ResourceConfig" not in payload
    assert (
        payload["ModelPackageConfig"]["ModelPackageGroupArn"]
        == "arn:aws:sagemaker:us-east-1:123456789012:model-package-group/guardian-sft-models"
    )


def test_train_sft_dry_run_preview_is_backend_aware_without_writes(train_cli) -> None:
    result = runner.invoke(
        app,
        [
            *base_args(),
            "--backend",
            "sft-trainer",
            "--base-model",
            HUB_MODEL,
            "--sft-training-type",
            "full",
            "--accept-eula",
            "--max-seq-length",
            "3000",
            "--dry-run",
        ],
    )
    assert result.exit_code == 0, result.output
    output = result.output
    assert "sft-trainer" in output
    assert "serverless" in output
    assert "Spot" in output
    assert "True (default)" not in output
    assert "full" in output
    assert "Accept EULA" in output
    assert HUB_MODEL in output
    assert "4K" in output
    assert "guardian-sft-models" in output
    assert "Hyperparameters" not in output
    assert "Output repo" not in output
    assert_no_writes(train_cli)


def test_train_sft_completed_summary_shows_model_package_arn(train_cli) -> None:
    arn = "arn:aws:sagemaker:us-east-1:123456789012:model-package/guardian-sft-models/1"
    train_cli.responses[("sagemaker", "DescribeTrainingJob")] = training_job_response(
        name="placeholder",
        status="Completed",
        training_seconds=300,
        billable_seconds=310,
        output_model_package_arn=arn,
    )
    result = runner.invoke(
        app,
        [
            *base_args(),
            "--backend",
            "sft-trainer",
            "--base-model",
            HUB_MODEL,
            "--yes",
        ],
    )
    assert result.exit_code == 0, result.output
    assert "SageMaker training summary" in result.output
    assert "sft-trainer" in result.output
    assert f"model package ARN: {arn}" in result.output


def test_train_sft_rejects_export_gguf_before_preflight(train_cli) -> None:
    result = runner.invoke(
        app,
        [
            *base_args(),
            "--backend",
            "sft-trainer",
            "--base-model",
            HUB_MODEL,
            "--export-gguf",
            "--dry-run",
        ],
    )
    assert result.exit_code == 2, result.output
    assert "export-gguf" in result.output
    assert "model-trainer" in result.output
    assert train_cli.sessions == []
    assert train_cli.hf.calls == []
    assert_no_writes(train_cli)


def test_train_sft_rejects_hf_repo_base_model_with_diagnostic(train_cli) -> None:
    result = runner.invoke(
        app,
        [*base_args(), "--backend", "sft-trainer", "--dry-run"],
    )
    assert result.exit_code == 2, result.output
    assert "base_model" in result.output
    assert "Janat96/guardian-qwen-latin" in result.output
    assert "--base-model" in result.output
    assert train_cli.sessions == []


def test_train_model_trainer_rejects_sft_only_option(train_cli) -> None:
    result = runner.invoke(
        app,
        [*base_args(), "--sft-compute", "serverless", "--dry-run"],
    )
    assert result.exit_code == 2, result.output
    assert "sft_compute" in result.output
    assert "sft-trainer" in result.output
    assert train_cli.sessions == []


def test_train_max_run_recomputes_default_max_wait_in_preview(train_cli) -> None:
    result = runner.invoke(
        app,
        [*base_args(), "--dry-run", "--max-run", "600"],
    )
    assert result.exit_code == 0, result.output
    assert "10m (600s)" in result.output
    assert "40m (2,400s)" in result.output


def test_train_invalid_region_rejected_before_aws_checks(train_cli) -> None:
    result = runner.invoke(
        app,
        [*base_args(), "--dry-run", "--region", "east-us-1"],
    )
    assert result.exit_code == 2, result.output
    assert "east-us-1" in result.output
    assert "not a valid AWS region code" in result.output
    assert "us-east-1" in result.output
    assert train_cli.sessions == []


def test_train_invalid_max_wait_exits_2_with_field_diagnostic(train_cli) -> None:
    result = runner.invoke(
        app,
        [*base_args(), "--max-run", "1800", "--max-wait", "900"],
    )
    assert result.exit_code == 2, result.output
    assert "max_wait" in result.output
    assert "max_wait must be greater than max_run" in result.output


def test_train_wait_non_completed_exits_2(train_cli) -> None:
    train_cli.responses[("sagemaker", "DescribeTrainingJob")] = training_job_response(
        name="placeholder",
        status="Failed",
        secondary_status="MaxRuntimeExceeded",
        failure_reason="MaxRuntimeExceeded: hit max_run",
        training_seconds=70,
        billable_seconds=75,
    )
    result = runner.invoke(
        app,
        [*base_args(), "--yes"],
    )
    assert result.exit_code == 2, result.output
    assert "SageMaker training summary" in result.output
    assert "Failed" in result.output
    assert "MaxRuntimeExceeded: hit max_run" in result.output


def test_train_operation_error_renders_diagnostic_and_exits_2(train_cli) -> None:
    def fail(_params):
        raise ClientError(
            {
                "Error": {"Code": "AccessDeniedException", "Message": "no permission"},
                "ResponseMetadata": {
                    "RequestId": "req-cli-123",
                    "HTTPStatusCode": 400,
                },
            },
            "CreateTrainingJob",
        )

    train_cli.responses[("sagemaker", "CreateTrainingJob")] = fail
    result = runner.invoke(app, [*base_args(), "--yes", "--no-wait"])
    assert result.exit_code == 2, result.output
    output = result.output
    assert "AccessDeniedException" in output
    assert "no permission" in output
    assert "req-cli-123" in output
    assert "error_code" in output or "error_code: AccessDeniedException" in output
    assert TOKEN not in output


def test_train_missing_hf_token_redacts_error(monkeypatch, train_cli) -> None:
    monkeypatch.delenv("HF_TOKEN", raising=False)
    monkeypatch.delenv("GUARDIAN_HF_TOKEN", raising=False)
    result = runner.invoke(app, [*base_args(), "--dry-run"])
    assert result.exit_code == 2, result.output
    assert "HF_TOKEN" in result.output
    assert "hf_token" in result.output
    assert "<redacted>" in result.output
    assert train_cli.sessions == []


def test_train_env_settings_reach_preview_and_redact_token(
    train_cli, monkeypatch
) -> None:
    monkeypatch.setenv("GUARDIAN_SAGEMAKER_ROLE_ARN", ROLE_ARN)
    monkeypatch.setenv("GUARDIAN_REGION", "us-east-1")
    monkeypatch.setenv("GUARDIAN_MAX_RUN", "900")
    monkeypatch.setenv("GUARDIAN_BACKEND", "model-trainer")
    result = runner.invoke(app, ["train", "--dry-run"])
    assert result.exit_code == 0, result.output
    assert ROLE_ARN in result.output
    assert "us-east-1" in result.output
    assert "15m (900s)" in result.output
    assert "45m (2,700s)" in result.output
    assert "HF_TOKEN=<redacted>" in result.output
    assert TOKEN not in result.output


def test_train_interactive_yes_confirmation_submits(train_cli) -> None:
    result = runner.invoke(app, [*base_args(), "--no-wait"], input="y\n")
    assert result.exit_code == 0, result.output
    assert "Submit this SageMaker training job to AWS?" in result.output
    assert "Submitted SageMaker training job:" in result.output
    assert ("sagemaker", "CreateTrainingJob") in train_cli.operations


@pytest.mark.parametrize(
    ("extra_args", "expected_field", "expected_value"),
    [
        (["--max-seq-length", "0"], "max_seq_length", "0"),
        (["--s3-bucket", "Bad_Bucket"], "s3_bucket", "Bad_Bucket"),
        (["--max-run", "0"], "max_run", "0"),
        (["--lr", "-1"], "learning_rate", "-1"),
        (["--batch-size", "0"], "batch_size", "0"),
        (["--gradient-accumulation-steps", "0"], "gradient_accumulation_steps", "0"),
        (["--save-steps", "0"], "save_steps", "0"),
        (["--dataloader-num-workers", "-1"], "dataloader_num_workers", "-1"),
        (["--max-rows", "-1"], "max_rows", "-1"),
        (["--s3-prefix", "a/../b"], "s3_prefix", "a/../b"),
        (
            ["--backend", "sft-trainer", "--base-model", HUB_MODEL, "--epochs", "2"],
            "epochs",
            "2",
        ),
        (
            [
                "--backend",
                "sft-trainer",
                "--base-model",
                HUB_MODEL,
                "--instance-type",
                "ml.p5.48xlarge",
            ],
            "instance_type",
            "ml.p5.48xlarge",
        ),
        (
            [
                "--backend",
                "sft-trainer",
                "--base-model",
                HUB_MODEL,
                "--no-completion-only",
            ],
            "completion_only",
            "False",
        ),
        (
            [
                "--backend",
                "sft-trainer",
                "--base-model",
                HUB_MODEL,
                "--no-use-liger-kernel",
            ],
            "use_liger_kernel",
            "False",
        ),
        (
            [
                "--backend",
                "sft-trainer",
                "--base-model",
                HUB_MODEL,
                "--gradient-checkpointing",
            ],
            "gradient_checkpointing",
            "True",
        ),
        (
            [
                "--backend",
                "sft-trainer",
                "--base-model",
                HUB_MODEL,
                "--output-revision",
                "runs/custom",
            ],
            "output_revision",
            "runs/custom",
        ),
        (
            [
                "--backend",
                "sft-trainer",
                "--base-model",
                HUB_MODEL,
                "--gradient-accumulation-steps",
                "2",
            ],
            "gradient_accumulation_steps",
            "2",
        ),
        (
            [
                "--backend",
                "sft-trainer",
                "--base-model",
                HUB_MODEL,
                "--save-steps",
                "250",
            ],
            "save_steps",
            "250",
        ),
        (
            [
                "--backend",
                "sft-trainer",
                "--base-model",
                HUB_MODEL,
                "--dataloader-num-workers",
                "4",
            ],
            "dataloader_num_workers",
            "4",
        ),
    ],
)
def test_train_invalid_arguments_report_field_value_and_fix_hint(
    train_cli, extra_args, expected_field, expected_value
) -> None:
    result = runner.invoke(app, [*base_args(), "--dry-run", *extra_args])
    assert result.exit_code == 2, result.output
    output = result.output
    assert expected_field in output
    assert expected_value.lower() in output.lower()
    assert "supplied:" in output
    assert "hint:" in output
    assert train_cli.sessions == []


def test_train_sft_serverful_rejects_windows_only_or_builds_plain_compute(
    train_cli,
) -> None:
    # Serverful managed SFT is constructed with plain TrainingJobCompute. The
    # installed SDK 3.33.0 has a Windows temp-file issue in its serverful recipe
    # download, so this contract asserts the documented compute selection and
    # no Spot claim without claiming a successful live serverful submission.
    result = runner.invoke(
        app,
        [
            *base_args(),
            "--backend",
            "sft-trainer",
            "--base-model",
            HUB_MODEL,
            "--sft-compute",
            "serverful",
            "--instance-type",
            "ml.p5.48xlarge",
            "--dry-run",
        ],
    )
    assert result.exit_code == 0, result.output
    assert "serverful" in result.output
    assert "ml.p5.48xlarge" in result.output
    assert "plain TrainingJobCompute" in result.output
    assert "False" in result.output
    assert "not used — serverful" in result.output


def test_merge_training_settings_recomputes_max_wait_only_without_explicit_wait() -> None:
    base = TrainingSettings(_env_file=None)
    merged = merge_training_settings(base, {"max_run": 600, "max_wait": None})
    assert merged.max_wait == 2400
    explicit_wait = merge_training_settings(base, {"max_run": 600, "max_wait": 5000})
    assert explicit_wait.max_wait == 5000


def test_merge_training_settings_preserves_env_max_wait(monkeypatch) -> None:
    monkeypatch.setenv("GUARDIAN_MAX_RUN", "900")
    monkeypatch.setenv("GUARDIAN_MAX_WAIT", "5000")
    base = TrainingSettings(_env_file=None)
    merged = merge_training_settings(base, {"max_run": 600, "max_wait": None})
    assert merged.max_run == 600
    assert merged.max_wait == 5000


def test_train_cli_dispatches_each_backend_to_its_own_builder_and_submitter(
    monkeypatch: pytest.MonkeyPatch, train_cli, tmp_path
) -> None:
    from cerberus_training.export import ExportFormat
    from cerberus_training.training.config import TrainingBackend
    from cerberus_training.training.dataset import PreparedDataset
    from cerberus_training.training.plan import TrainingPlan, build_s3_locations
    from cerberus_training.training.submission import SubmittedJob

    events: list[str] = []

    def fake_builder(
        settings: TrainingSettings, aws: object, work_dir: object
    ) -> TrainingPlan:
        del work_dir
        from cerberus_training.training.preflight import AwsIdentity

        assert isinstance(aws, AwsIdentity)
        events.append(f"plan:{settings.backend.value}")
        data_file = tmp_path / f"{settings.backend.value}.jsonl"
        data_file.write_text(PAYLOAD, encoding="utf-8")
        prepared = PreparedDataset(
            path=data_file,
            sha256="b" * 64,
            stats=ExportStats(
                rows_written=2,
                skipped_invalid=0,
                total_rows=2,
                output=data_file,
                format=ExportFormat.MESSAGES,
                split="train",
                approve_count=1,
                deny_count=1,
            ),
        )
        job_name = f"job-{settings.backend.value}"
        locations = build_s3_locations(aws, settings, job_name)
        training_image = (
            "img-uri"
            if settings.backend is TrainingBackend.MODEL_TRAINER
            else None
        )
        preview = plan_module.build_training_preview(
            settings, aws, job_name, prepared, locations, training_image
        )
        return TrainingPlan(
            settings=settings,
            aws=aws,
            job_name=job_name,
            dataset=prepared,
            locations=locations,
            training_image=training_image,
            source_dir=None,
            preview=preview,
        )

    def fake_ensure_repo(settings: TrainingSettings, token: str) -> None:
        del token
        events.append(f"ensure_repo:{settings.backend.value}")

    def fake_upload(aws: object, uri: str, path: Path) -> None:
        del aws, uri
        events.append(f"upload:{path.name}")

    def fake_submit_model(plan: TrainingPlan, token: str) -> SubmittedJob:
        del token
        events.append(f"submit_model:{plan.job_name}")
        return SubmittedJob(job_name=plan.job_name, trainer=object())

    def fake_submit_sft(plan: TrainingPlan) -> SubmittedJob:
        events.append(f"submit_sft:{plan.job_name}")
        return SubmittedJob(job_name=plan.job_name, trainer=object())

    monkeypatch.setattr("cerberus_training.cli.build_training_plan", fake_builder)
    monkeypatch.setattr("cerberus_training.cli.ensure_output_repo", fake_ensure_repo)
    monkeypatch.setattr("cerberus_training.cli.upload_dataset", fake_upload)
    monkeypatch.setattr("cerberus_training.cli.submit_model_trainer", fake_submit_model)
    monkeypatch.setattr("cerberus_training.cli.submit_sft_trainer", fake_submit_sft)

    model_res = runner.invoke(
        app,
        [*base_args(), "--backend", "model-trainer", "--yes", "--no-wait"],
    )
    assert model_res.exit_code == 0, model_res.output

    sft_res = runner.invoke(
        app,
        [
            *base_args(),
            "--backend",
            "sft-trainer",
            "--base-model",
            HUB_MODEL,
            "--yes",
            "--no-wait",
        ],
    )
    assert sft_res.exit_code == 0, sft_res.output

    assert events == [
        "plan:model-trainer",
        "ensure_repo:model-trainer",
        "upload:model-trainer.jsonl",
        "submit_model:job-model-trainer",
        "plan:sft-trainer",
        "upload:sft-trainer.jsonl",
        "submit_sft:job-sft-trainer",
    ]


def test_train_cli_dataset_s3_uri_skips_export_and_upload(train_cli) -> None:
    reused_uri = "s3://sagemaker-us-east-1-123456789012/guardian/shared/train_250k.jsonl"
    train_cli.responses[("s3", "HeadObject")] = {"ContentLength": 200_000_000}

    result = runner.invoke(
        app,
        [
            *base_args(),
            "--dataset-s3-uri",
            reused_uri,
            "--yes",
            "--no-wait",
        ],
    )

    assert result.exit_code == 0, result.output
    assert "(reused from S3)" in result.output
    assert reused_uri in result.output
    assert train_cli.dataset_loads == []
    assert train_cli.exports == []
    assert ("s3", "HeadObject") in train_cli.operations
    assert not any(
        service == "s3" and op == "PutObject" and "train_250k.jsonl" in str(req)
        for service, op, req in (
            (c.service, c.operation, c.params)
            for s in train_cli.sessions
            for c in s.calls
        )
    )
    import json

    body = train_cli.all_requests_to("sagemaker", "CreateTrainingJob")[0]["body"]
    payload = json.loads(body.decode("utf-8"))
    train_channel = [
        ch for ch in payload["InputDataConfig"] if ch["ChannelName"] == "train"
    ][0]
    assert train_channel["DataSource"]["S3DataSource"]["S3Uri"] == reused_uri
    assert payload["HyperParameters"]["dataset_path"] == "/opt/ml/input/data/train/train_250k.jsonl"


class FakeTrainingTracking:
    """In-memory GuardianTracking double for CLI lineage tests."""

    instances: list["FakeTrainingTracking"] = []

    def __init__(self) -> None:
        self.settings: TrainingSettings | None = None
        self.found: list[str] = []
        self.started: list[dict[str, object]] = []
        self.updated: list[dict[str, object]] = []
        self.finished: list[dict[str, object]] = []
        self.models: list[dict[str, object]] = []
        self.run = None

    @classmethod
    def from_training_settings(cls, settings: TrainingSettings) -> "FakeTrainingTracking":
        instance = cls()
        instance.settings = settings
        cls.instances.append(instance)
        return instance

    def find_training_run(self, job_name: str):
        self.found.append(job_name)
        return None

    def start_training_run(self, *, run_name: str, params, tags):
        from cerberus_training.ports.tracking import RunRef

        self.started.append({"run_name": run_name, "params": dict(params), "tags": dict(tags)})
        self.run = RunRef(
            run_id="train-run-1",
            experiment_id="exp-train",
            experiment="guardian-train",
        )
        return self.run

    def update_training_run(self, run, *, tags=None, metrics=None):
        self.updated.append(
            {"run": run, "tags": dict(tags or {}), "metrics": dict(metrics or {})}
        )

    def finish_training_run(self, run, *, status: str, tags=None, metrics=None):
        self.finished.append(
            {
                "run": run,
                "status": status,
                "tags": dict(tags or {}),
                "metrics": dict(metrics or {}),
            }
        )

    def register_model_version(self, **kwargs):
        self.models.append(dict(kwargs))
        return None


def _install_fake_tracking(monkeypatch: pytest.MonkeyPatch) -> type[FakeTrainingTracking]:
    FakeTrainingTracking.instances = []
    monkeypatch.setattr("cerberus_training.cli.GuardianTracking", FakeTrainingTracking)
    return FakeTrainingTracking


def test_train_dry_run_and_cancel_do_not_log_to_mlflow(
    train_cli, monkeypatch
) -> None:
    fake = _install_fake_tracking(monkeypatch)
    dry = runner.invoke(app, [*base_args(), "--dry-run", "--mlflow"])
    assert dry.exit_code == 0, dry.output
    cancel = runner.invoke(app, [*base_args(), "--mlflow"], input="n\n")
    assert cancel.exit_code == 0, cancel.output
    assert fake.instances == [] or all(
        not instance.started for instance in fake.instances
    )


def test_train_no_wait_logs_training_run_with_plan_revision_and_tuning_flags(
    train_cli, monkeypatch
) -> None:
    fake = _install_fake_tracking(monkeypatch)
    result = runner.invoke(
        app,
        [
            *base_args(),
            "--yes",
            "--no-wait",
            "--mlflow",
            "--output-revision",
            "runs/smoke",
            "--batch-size",
            "16",
            "--save-steps",
            "250",
        ],
    )
    assert result.exit_code == 0, result.output
    assert len(fake.instances) == 1
    instance = fake.instances[0]
    assert len(instance.started) == 1
    start = instance.started[0]
    assert start["tags"]["guardian.model_revision"] == "runs/smoke"
    assert start["tags"]["guardian.run_type"] == "training"
    assert start["tags"]["guardian.sagemaker_job_name"].startswith(
        "guardian-model-trainer-"
    )
    assert start["tags"]["guardian.dataset_source"] == "huggingface"
    assert start["tags"]["guardian.dataset"] == "Janat96/guardian-dataset-english"
    assert start["params"]["batch_size"] == 16
    assert start["params"]["save_steps"] == 250
    assert start["params"]["use_liger_kernel"] == "true"
    assert start["params"]["gradient_checkpointing"] == "false"
    assert instance.finished == []
    assert any(
        update["tags"].get("guardian.training_status") == "submitted_unmonitored"
        for update in instance.updated
    )


def test_train_wait_finishes_run_and_registers_model_version(
    train_cli, monkeypatch
) -> None:
    fake = _install_fake_tracking(monkeypatch)
    train_cli.responses[("sagemaker", "DescribeTrainingJob")] = training_job_response(
        name="placeholder",
        status="Completed",
        secondary_status="Completed",
        training_seconds=80,
        billable_seconds=90,
    )
    result = runner.invoke(
        app,
        [
            *base_args(),
            "--yes",
            "--mlflow",
            "--output-revision",
            "runs/smoke",
        ],
    )
    assert result.exit_code == 0, result.output
    instance = fake.instances[0]
    assert len(instance.finished) == 1
    finished = instance.finished[0]
    assert finished["status"] == "FINISHED"
    assert finished["tags"]["guardian.training_status"] == "completed"
    assert finished["metrics"]["billable_seconds"] == 90.0
    assert instance.models
    model = instance.models[0]
    assert model["name"] == "Janat96/guardian-qwen-latin-sft"
    assert model["source"].endswith("/tree/runs/smoke")
    assert model["tags"]["guardian.model_revision"] == "runs/smoke"
    assert "--model-revision runs/smoke" in result.output


def test_train_wait_failed_job_finishes_run_as_failed(
    train_cli, monkeypatch
) -> None:
    fake = _install_fake_tracking(monkeypatch)
    train_cli.responses[("sagemaker", "DescribeTrainingJob")] = training_job_response(
        name="placeholder",
        status="Failed",
        secondary_status="MaxRuntimeExceeded",
        failure_reason="MaxRuntimeExceeded: hit max_run",
        training_seconds=70,
        billable_seconds=75,
    )
    result = runner.invoke(app, [*base_args(), "--yes", "--mlflow"])
    assert result.exit_code == 2, result.output
    instance = fake.instances[0]
    finished = instance.finished[0]
    assert finished["status"] == "FAILED"
    assert finished["tags"]["guardian.training_status"] == "failed"
    assert finished["tags"]["guardian.failure_reason"] == "MaxRuntimeExceeded: hit max_run"
    assert instance.models == []
