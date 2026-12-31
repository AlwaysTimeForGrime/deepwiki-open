"""Prepare the train-split JSONL dataset used by SageMaker training jobs."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path

from cerberus_training.export import (
    ExportFormat,
    ExportStats,
    export_training_dataset,
    load_training_dataset,
)
from cerberus_training.training.config import TrainingSettings


@dataclass(frozen=True)
class PreparedDataset:
    """Local exported training dataset with its content hash."""

    path: Path
    stats: ExportStats
    sha256: str


def prepare_training_dataset(
    settings: TrainingSettings,
    work_dir: Path,
) -> PreparedDataset:
    """Export the dataset train split as messages JSONL and hash the output."""
    loaded = load_training_dataset(settings.dataset, "train")
    output = work_dir / "train.jsonl"
    stats = export_training_dataset(
        loaded,
        output=output,
        fmt=ExportFormat.MESSAGES,
        split="train",
        max_rows=settings.max_rows,
        seed=settings.seed,
    )
    digest = hashlib.sha256(output.read_bytes()).hexdigest()
    return PreparedDataset(path=output, stats=stats, sha256=digest)
