"""Custom SageMaker ModelTrainer backend for Guardian Spot training jobs."""

from __future__ import annotations

from pathlib import Path

import boto3
from botocore.exceptions import BotoCoreError, ClientError
from sagemaker.core.helper.session_helper import Session
from sagemaker.core.shapes import (
    CheckpointConfig,
    OutputDataConfig,
    StoppingCondition,
)
from sagemaker.core.training.configs import Compute, InputData, SourceCode
from sagemaker.train import ModelTrainer  # pylint: disable=no-name-in-module

from guardian.training.config import (
    TrainingSettings,
    validate_backend_constraints,
    validate_environment_map,
)
from guardian.training.diagnostics import (
    Diagnostic,
    DiagnosticError,
    client_error_diagnostic,
)
from guardian.training.plan import TrainingPlan
from guardian.training.submission import SubmittedJob


def remote_source_dir() -> Path:
    """Return the packaged directory containing the remote training payload."""
    return Path(__file__).parent / "remote"


def build_compute(settings: TrainingSettings) -> Compute:
    """Build a single-instance Compute configuration (Spot by default)."""
    return Compute(
        instance_type=settings.instance_type,
        instance_count=1,
        volume_size_in_gb=30,
        enable_managed_spot_training=settings.spot,
    )


def build_stopping_condition(settings: TrainingSettings) -> StoppingCondition:
    """Build the hard runtime (and Spot wait) limits for the training job."""
    if settings.spot:
        return StoppingCondition(
            max_runtime_in_seconds=settings.max_run,
            max_wait_time_in_seconds=settings.max_wait,
        )
    return StoppingCondition(
        max_runtime_in_seconds=settings.max_run,
    )


def _bool_text(value: bool) -> str:
    return "true" if value else "false"


def build_hyperparameters(plan: TrainingPlan) -> dict[str, str]:
    """Build string hyperparameters passed to the remote training payload."""
    settings = plan.settings
    return {
        "model_id": settings.base_model,
        "output_repo": settings.output_repo,
        "epochs": str(settings.epochs),
        "learning_rate": str(settings.learning_rate),
        "batch_size": str(settings.batch_size),
        "max_seq_length": str(settings.max_seq_length),
        "completion_only": _bool_text(settings.completion_only),
        "export_gguf": _bool_text(settings.export_gguf),
        "quant": settings.quant,
        "seed": str(settings.seed),
    }


def build_model_trainer(
    plan: TrainingPlan,
    hf_token: str,
    *,
    sagemaker_session: Session | None = None,
) -> ModelTrainer:
    """Construct the SageMaker v3 ModelTrainer for a custom Spot job."""
    validate_backend_constraints(plan.settings)
    settings = plan.settings
    # pyrefly: ignore[implicit-bool]
    session = sagemaker_session or Session(
        boto_session=boto3.Session(region_name=plan.aws.region)
    )
    environment = {
        "HF_TOKEN": hf_token,
        "HF_HUB_DISABLE_TELEMETRY": "1",
    }
    validate_environment_map(environment)
    return ModelTrainer(
        sagemaker_session=session,
        role=settings.sagemaker_role_arn,
        base_job_name=plan.job_name,
        training_image=plan.training_image,
        source_code=SourceCode(
            source_dir=str(remote_source_dir()),
            entry_script="entrypoint.py",
            requirements="requirements.txt",
        ),
        compute=build_compute(settings),
        stopping_condition=build_stopping_condition(settings),
        checkpoint_config=CheckpointConfig(
            s3_uri=plan.locations.checkpoint_s3_uri,
            local_path="/opt/ml/checkpoints",
        ),
        output_data_config=OutputDataConfig(
            s3_output_path=plan.locations.output_s3_uri
        ),
        input_data_config=[
            InputData(
                channel_name="train",
                data_source=plan.locations.training_data_uri,
            )
        ],
        hyperparameters=build_hyperparameters(plan),
        environment=environment,
    )


def submit_model_trainer(
    plan: TrainingPlan,
    hf_token: str,
    *,
    dry_run: bool = False,
    sagemaker_session: Session | None = None,
) -> SubmittedJob:
    """Validate/submit the custom Spot ModelTrainer job."""
    try:
        # pyrefly: ignore[unknown-variable-type]
        trainer = build_model_trainer(
            plan,
            hf_token,
            sagemaker_session=sagemaker_session,
        )
    except DiagnosticError:
        raise
    except (ClientError, BotoCoreError, ValueError, RuntimeError, OSError) as exc:
        if isinstance(exc, ClientError):
            raise client_error_diagnostic(
                exc,
                operation="model-trainer setup",
                service="sagemaker",
                region=plan.aws.region,
                context={
                    "base_model": plan.settings.base_model,
                    "instance_type": plan.settings.instance_type,
                },
                hints=(
                    "Check the SageMaker execution role, region, and training configuration.",
                ),
            ) from exc
        raise DiagnosticError(
            Diagnostic(
                summary="Custom model-trainer setup failed",
                reason=f"{type(exc).__name__}: {exc}",
                hints=(
                    "Review the training image, source payload, role ARN, and hyperparameters.",
                ),
                context={
                    "region": plan.aws.region,
                    "instance_type": plan.settings.instance_type,
                },
            )
        ) from exc
    captured: list[object] = []

    def capture(job: object) -> None:
        captured.append(job)

    try:
        # pyrefly: ignore[unknown-attribute-access]
        trainer.train(
            wait=False,
            logs=False,
            dry_run=dry_run,
            on_submit=capture,
        )
    except DiagnosticError:
        raise
    except (ClientError, BotoCoreError, ValueError, RuntimeError, OSError) as exc:
        if isinstance(exc, ClientError):
            raise client_error_diagnostic(
                exc,
                operation="sagemaker:CreateTrainingJob",
                service="sagemaker",
                region=plan.aws.region,
                context={
                    "base_model": plan.settings.base_model,
                    "instance_type": plan.settings.instance_type,
                    "s3_bucket": plan.aws.bucket,
                },
                hints=(
                    "Verify the role ARN permissions, region, bucket access, and instance type availability.",
                ),
            ) from exc
        raise DiagnosticError(
            Diagnostic(
                summary="Custom model-trainer submission failed",
                reason=f"{type(exc).__name__}: {exc}",
                hints=(
                    "Review the preview values, role ARN, region, and SageMaker service limits.",
                ),
                context={
                    "base_model": plan.settings.base_model,
                    "region": plan.aws.region,
                },
            )
        ) from exc
    if dry_run:
        return SubmittedJob(
            job_name=plan.job_name,
            # pyrefly: ignore[unknown-argument-type]
            trainer=trainer,
            training_job=None,
            dry_run=True,
        )
    # pyrefly: ignore[implicit-bool]
    training_job = captured[-1] if captured else getattr(
        trainer, "latest_training_job", None  # pyrefly: ignore[unknown-argument-type]
    )
    # pyrefly: ignore[implicit-bool]
    job_name = getattr(training_job, "training_job_name", None) or plan.job_name
    return SubmittedJob(
        job_name=str(job_name),
        # pyrefly: ignore[unknown-argument-type]
        trainer=trainer,
        training_job=training_job,
    )
