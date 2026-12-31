"""Managed SageMaker SFTTrainer backend using documented v3 APIs only."""

from __future__ import annotations

import boto3
from botocore.exceptions import BotoCoreError, ClientError
from sagemaker.core.helper.session_helper import Session
from sagemaker.core.resources import ModelPackageGroup
from sagemaker.core.shapes import StoppingCondition
from sagemaker.core.training.configs import TrainingJobCompute
from sagemaker.train import SFTTrainer  # pylint: disable=no-name-in-module
from sagemaker.train.common import TrainingType  # pylint: disable=no-name-in-module

from cerberus_training.training.config import (
    sequence_length_bucket,
    validate_backend_constraints,
)
from cerberus_training.training.diagnostics import (
    Diagnostic,
    DiagnosticError,
    client_error_diagnostic,
)
from cerberus_training.training.plan import TrainingPlan
from cerberus_training.training.submission import SubmittedJob

_GROUP_NOT_FOUND_CODES = {"ResourceNotFound", "ResourceNotFoundException"}


def _sagemaker_session(plan: TrainingPlan, session: Session | None = None) -> Session:
    if session is not None:
        return session
    return Session(boto_session=boto3.Session(region_name=plan.aws.region))


def _training_type(plan: TrainingPlan) -> TrainingType:
    mode = plan.settings.effective_sft_training_type
    return TrainingType.FULL if mode == "full" else TrainingType.LORA


def _compute(plan: TrainingPlan) -> TrainingJobCompute | None:
    if plan.settings.effective_sft_compute == "serverless":
        return None
    return TrainingJobCompute(
        instance_type=plan.settings.instance_type,
        instance_count=1,
    )


def _stopping_condition(plan: TrainingPlan) -> StoppingCondition:
    assert plan.settings.max_wait is not None
    return StoppingCondition(
        max_runtime_in_seconds=plan.settings.max_run,
        max_wait_time_in_seconds=plan.settings.max_wait,
    )


def _sdk_model_package_group(
    plan: TrainingPlan,
    session: Session,
    *,
    create_missing: bool,
) -> str | ModelPackageGroup | None:
    """Resolve a serverless model package group through SDK resources.

    Serverful SFT does not use managed model package group configuration; the
    documented path leaves it unset. For serverless SFT, names are resolved with
    ``ModelPackageGroup.get``; a missing group is created with the official
    ``ModelPackageGroup.create`` resource only when ``create_missing`` is true.
    """
    settings = plan.settings
    if settings.effective_sft_compute != "serverless":
        return None
    group = settings.model_package_group.strip()
    # pyrefly: ignore[implicit-bool]
    if not group:
        return None
    if group.startswith("arn:aws:sagemaker:"):
        return group
    if not create_missing:
        return group

    # pyrefly: ignore[unknown-attribute-access, unknown-variable-type]
    boto_session = session.boto_session
    region = plan.aws.region
    try:
        # pyrefly: ignore[partially-unknown-type]
        resolved = ModelPackageGroup.get(
            model_package_group_name=group,
            # pyrefly: ignore[unknown-argument-type]
            session=boto_session,
            region=region,
        )
    except ClientError as exc:
        code = str(
            (exc.response or {}).get("Error", {}).get("Code", "")
        )
        if code not in _GROUP_NOT_FOUND_CODES:
            raise client_error_diagnostic(
                exc,
                operation="sagemaker:DescribeModelPackageGroup",
                service="sagemaker",
                region=region,
                context={"model_package_group": group},
                hints=(
                    "Verify caller permissions and the model package group configuration.",
                ),
            ) from exc
        try:
            # pyrefly: ignore[partially-unknown-type]
            resolved = ModelPackageGroup.create(
                model_package_group_name=group,
                model_package_group_description="Guardian managed SFT models",
                # pyrefly: ignore[unknown-argument-type]
                session=boto_session,
                region=region,
            )
        except ClientError as create_exc:
            raise client_error_diagnostic(
                create_exc,
                operation="sagemaker:CreateModelPackageGroup",
                service="sagemaker",
                region=region,
                context={"model_package_group": group},
                hints=(
                    "Ensure the caller can create the model package group, or pass an existing ARN.",
                ),
            ) from create_exc
    except BotoCoreError as exc:
        raise DiagnosticError(
            Diagnostic(
                summary="Unable to resolve SageMaker model package group",
                field="model_package_group",
                value=group,
                expected="an existing model package group name or ARN",
                reason=f"{type(exc).__name__}: {exc}",
                hints=(
                    "Check AWS credentials, region, and network access.",
                ),
            )
        ) from exc
    # pyrefly: ignore[implicit-bool]
    if resolved is None or not getattr(resolved, "model_package_group_arn", None):
        raise DiagnosticError(
            Diagnostic(
                summary="Unable to resolve SageMaker model package group",
                field="model_package_group",
                value=group,
                expected="an existing model package group name or ARN",
                reason="SDK resource returned no model_package_group_arn",
                hints=(
                    "Verify the model package group exists and is accessible in the selected region.",
                ),
            )
        )
    return resolved


def build_sft_trainer(
    plan: TrainingPlan,
    *,
    sagemaker_session: Session | None = None,
    model_package_group: str | ModelPackageGroup | None = None,
    resolve_group: bool = False,
) -> SFTTrainer:
    """Build the documented SageMaker v3 SFTTrainer for the selected compute mode."""
    validate_backend_constraints(plan.settings)
    session = _sagemaker_session(plan, sagemaker_session)
    settings = plan.settings
    if settings.effective_sft_compute == "serverless":
        if model_package_group is None:
            model_package_group = _sdk_model_package_group(
                plan, session, create_missing=resolve_group
            )
    else:
        model_package_group = None
    return SFTTrainer(
        model=settings.base_model,
        training_type=_training_type(plan),
        model_package_group=model_package_group,
        training_dataset=plan.locations.training_data_uri,
        s3_output_path=plan.locations.output_s3_uri,
        compute=_compute(plan),
        stopping_condition=_stopping_condition(plan),
        sequence_length=sequence_length_bucket(settings.max_seq_length),
        accept_eula=settings.accept_eula_enabled,
        role=settings.sagemaker_role_arn,
        base_job_name=plan.job_name,
        sagemaker_session=session,
    )


def _wrap_sdk_error(exc: BaseException, plan: TrainingPlan) -> DiagnosticError:
    if isinstance(exc, DiagnosticError):
        return exc
    if isinstance(exc, PermissionError) and plan.settings.effective_sft_compute == "serverful":
        return DiagnosticError(
            Diagnostic(
                summary="Managed serverful SFT could not read its local recipe file",
                field="sft_compute",
                value="serverful",
                expected="a writable local temp directory and supported platform",
                reason=f"{type(exc).__name__}: {exc}",
                hints=(
                    "Installed SageMaker SDK 3.33.0 serverful recipe download keeps a "
                    "NamedTemporaryFile open, which fails on Windows.",
                    "Use --sft-compute serverless or run serverful SFT on Linux/WSL.",
                ),
                context={
                    "region": plan.aws.region,
                    "backend": "sft-trainer",
                    "base_model": plan.settings.base_model,
                },
            )
        )
    if isinstance(exc, ClientError):
        return client_error_diagnostic(
            exc,
            operation="managed SFT training",
            service="sagemaker",
            region=plan.aws.region,
            context={
                "base_model": plan.settings.base_model,
                "region": plan.aws.region,
            },
            hints=(
                "Validate --role-arn permissions, --region, and SageMaker Hub/model package access.",
            ),
        )
    text = str(exc)
    lowered = text.lower()
    field: str | None = None
    value: object | None = plan.settings.base_model
    expected: str | None = None
    hints: list[str] = []
    if "eula" in lowered:
        field = "accept_eula"
        value = plan.settings.accept_eula_enabled
        expected = "EULA acceptance for gated SageMaker Hub models"
        hints.append("Pass --accept-eula after reviewing the model EULA.")
    elif "hub" in lowered and "model" in lowered:
        field = "base_model"
        value = plan.settings.base_model
        expected = "a SageMaker Hub model ID or model-package ARN"
        hints.extend(
            [
                "Pass --base-model with a model ID from SFTTrainer.list_supported_models().",
                "For an arbitrary Hugging Face repo ID, use --backend model-trainer.",
            ]
        )
    elif "model_package_group" in lowered or "model package group" in lowered:
        field = "model_package_group"
        value = plan.settings.model_package_group
        expected = "an existing model package group name or ARN in this region"
        hints.append(
            "Pass --model-package-group NAME or an existing ARN; verify group permissions/region."
        )
    elif "dataset" in lowered or "data path" in lowered or "s3" in lowered:
        field = "training_data_uri"
        value = plan.locations.training_data_uri
        expected = "an existing S3 dataset path accessible to the execution role"
        hints.append(
            "Confirm the dataset was uploaded after confirmation and the bucket/path exists in this region."
        )
    hints.extend(
        [
            "Review the supplied model, region, role ARN, and SageMaker Hub availability.",
            "Run `SFTTrainer.list_supported_models()` to inspect supported Hub models.",
        ]
    )
    return DiagnosticError(
        Diagnostic(
            summary="Managed SFT validation/submission failed",
            field=field,
            value=value,
            expected=expected,
            reason=f"{type(exc).__name__}: {text}",
            hints=tuple(hints),
            context={
                "region": plan.aws.region,
                "backend": "sft-trainer",
                "base_model": plan.settings.base_model,
            },
        )
    )


def submit_sft_trainer(
    plan: TrainingPlan,
    *,
    dry_run: bool = False,
    sagemaker_session: Session | None = None,
) -> SubmittedJob:
    """Validate or submit the managed SFT job using documented SDK calls."""
    session = _sagemaker_session(plan, sagemaker_session)
    group_arg: str | ModelPackageGroup | None = None
    if plan.settings.effective_sft_compute == "serverless":
        group_arg = _sdk_model_package_group(
            plan,
            session,
            create_missing=not dry_run,
        )
    try:
        # pyrefly: ignore[unknown-variable-type]
        trainer = build_sft_trainer(
            plan,
            sagemaker_session=session,
            model_package_group=group_arg,
        )
    except DiagnosticError:
        raise
    except (ClientError, BotoCoreError, ValueError, RuntimeError, OSError) as exc:
        raise _wrap_sdk_error(exc, plan) from exc

    captured: list[object] = []

    def capture(job: object) -> None:
        captured.append(job)

    try:
        if not dry_run:
            # pyrefly: ignore[unknown-attribute-access]
            trainer.train(wait=False, dry_run=True, on_submit=capture)
        # pyrefly: ignore[unknown-attribute-access]
        trainer.train(wait=False, dry_run=dry_run, on_submit=capture)
    except DiagnosticError:
        raise
    except (ClientError, BotoCoreError, ValueError, RuntimeError, OSError) as exc:
        raise _wrap_sdk_error(exc, plan) from exc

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
