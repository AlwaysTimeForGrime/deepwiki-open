"""Opt-in Docker local-container smoke test for the custom remote entrypoint.

Set ``GUARDIAN_LOCAL_CONTAINER_TESTS=1`` with Docker running to execute the real
SageMaker SDK ``ModelTrainer(training_mode=Mode.LOCAL_CONTAINER)`` path against
the packaged ``training/remote`` source directory. The test uses a tiny HF model
and a one-row local dataset, disables Hugging Face upload inside the entrypoint
via ``GUARDIAN_SKIP_HF_UPLOAD=1``, and forces CPU-friendly training via
``GUARDIAN_TRAIN_CPU=1``.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
from sagemaker.core import image_uris
from sagemaker.core.helper.session_helper import Session
from sagemaker.core.training.configs import Compute, InputData, SourceCode
from sagemaker.train.model_trainer import Mode, ModelTrainer

from cerberus_training.training.model_trainer import remote_source_dir

pytestmark = [
    pytest.mark.local_container,
    pytest.mark.skipif(
        os.environ.get("GUARDIAN_LOCAL_CONTAINER_TESTS") != "1",
        reason="set GUARDIAN_LOCAL_CONTAINER_TESTS=1 to run Docker local-container smoke test",
    ),
]

ROLE_ARN = "arn:aws:iam::123456789012:role/SageMakerRole"


def _docker_available() -> bool:
    if shutil.which("docker") is None:
        return False
    try:
        result = subprocess.run(
            ["docker", "info"],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0


def test_custom_remote_entrypoint_runs_in_sdk_local_container(tmp_path) -> None:
    if not _docker_available():
        pytest.skip("Docker daemon is not available for local-container smoke test")

    train_dir = tmp_path / "data" / "train"
    train_dir.mkdir(parents=True)
    dataset_path = train_dir / "train.jsonl"
    rows = [
        {
            "messages": [
                {"role": "system", "content": "Respond with a JSON decision."},
                {"role": "user", "content": "Read the public README."},
                {
                    "role": "assistant",
                    "content": '{"reason":"safe public read","decision":"approve"}',
                },
            ]
        }
    ]
    dataset_path.write_text(
        "".join(json.dumps(row) + "\n" for row in rows),
        encoding="utf-8",
    )

    image = os.environ.get("GUARDIAN_LOCAL_TRAINING_IMAGE")
    if not image:
        image = image_uris.retrieve(
            framework="pytorch",
            region="us-east-1",
            version="2.0.0",
            py_version="py310",
            instance_type="ml.m5.xlarge",
            image_scope="training",
        )
    tiny_model = os.environ.get(
        "GUARDIAN_LOCAL_MODEL",
        "hf-internal-testing/tiny-random-LlamaForCausalLM",
    )
    trainer = ModelTrainer(
        sagemaker_session=Session(),
        training_image=image,
        source_code=SourceCode(
            source_dir=str(remote_source_dir()),
            entry_script="entrypoint.py",
            requirements="requirements.txt",
        ),
        compute=Compute(instance_type="local_cpu", instance_count=1),
        input_data_config=[
            InputData(channel_name="train", data_source=str(train_dir))
        ],
        hyperparameters={
            "model_id": tiny_model,
            "output_repo": "local/guardian-smoke",
            "epochs": "1",
            "learning_rate": "1e-5",
            "batch_size": "1",
            "max_seq_length": "64",
            "completion_only": "true",
            "export_gguf": "false",
            "quant": "Q4_K_M",
            "seed": "2026",
        },
        environment={
            "HF_TOKEN": os.environ.get("HF_TOKEN", ""),
            "GUARDIAN_SKIP_HF_UPLOAD": "1",
            "GUARDIAN_TRAIN_CPU": "1",
        },
        role=ROLE_ARN,
        base_job_name="guardian-local-container-smoke",
        training_mode=Mode.LOCAL_CONTAINER,
    )

    result = trainer.train(wait=True)
    assert result is not None
    assert trainer.latest_local_training_result is not None
    artifact_path = Path(trainer.latest_local_training_result.model_artifact_path)
    assert artifact_path.exists()
