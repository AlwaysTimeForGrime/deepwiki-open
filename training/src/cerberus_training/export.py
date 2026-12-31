"""Export Guardian datasets as supervised fine-tuning JSONL."""

from __future__ import annotations

import json
import logging
import random
from collections.abc import Mapping
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any, Protocol, assert_never

# pyrefly: ignore[implicit-reexport]
from datasets import load_dataset

from cerberus_training.prompt import load_prompt

LOGGER = logging.getLogger(__name__)


class ExportFormat(str, Enum):
    """Supported training-data layouts."""

    MESSAGES = "messages"
    PROMPT_COMPLETION = "prompt-completion"


class DatasetLike(Protocol):
    """Dataset interface required by the exporter."""

    def __len__(self) -> int:
        """Return the number of rows."""
        ...

    # pyrefly: ignore[explicit-any]
    def __getitem__(self, index: int) -> Mapping[str, Any]:
        """Return one row as a mapping."""
        ...


@dataclass(frozen=True)
class ExportStats:
    """Summary of a completed SFT export."""

    rows_written: int
    skipped_invalid: int
    total_rows: int
    output: Path
    format: ExportFormat
    split: str
    approve_count: int
    deny_count: int


# pyrefly: ignore[explicit-any]
def _row_value(row: Mapping[str, Any], key: str) -> str:
    # pyrefly: ignore[explicit-any-use]
    value = row.get(key, "")
    # pyrefly: ignore[explicit-any-use]
    return "" if value is None else str(value)


def build_example(
    # pyrefly: ignore[explicit-any]
    row: Mapping[str, Any],
    system_prompt: str,
    fmt: ExportFormat,
# pyrefly: ignore[explicit-any]
) -> dict[str, Any] | None:
    """Convert one dataset row to a training example, or None if invalid."""
    label = _row_value(row, "label").lower().strip()
    text = _row_value(row, "text")
    rationale = _row_value(row, "rationale").strip()
    # pyrefly: ignore[implicit-bool]
    if label not in ("approve", "deny") or not text or not rationale:
        return None
    target = json.dumps(
        {"reason": rationale, "decision": label},
        ensure_ascii=False,
    )
    fmt = fmt if isinstance(fmt, ExportFormat) else ExportFormat(fmt)
    match fmt:
        case ExportFormat.MESSAGES:
            return {
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": text},
                    {"role": "assistant", "content": target},
                ]
            }
        case ExportFormat.PROMPT_COMPLETION:
            return {
                "system": system_prompt,
                "prompt": text,
                "completion": target,
            }
        case _:
            assert_never(fmt)


def load_training_dataset(dataset_id: str, split: str = "train") -> DatasetLike:
    """Load a Hugging Face dataset split for training export."""
    LOGGER.info("Loading dataset %s (split=%s) ...", dataset_id, split)
    # pyrefly: ignore[bad-return]
    return load_dataset(dataset_id, split=split)  # type: ignore[return-value]


def export_training_dataset(
    dataset: DatasetLike,
    *,
    output: Path,
    fmt: ExportFormat = ExportFormat.MESSAGES,
    split: str = "train",
    max_rows: int = 0,
    seed: int = 2026,
    system_prompt: str | None = None,
) -> ExportStats:
    """Write a chat/SFT JSONL file from a dataset split."""
    if split.strip().lower() == "validation":
        raise ValueError(
            "refusing to export the validation split as training data; "
            "use --split train"
        )
    if max_rows < 0:
        raise ValueError("max_rows must be >= 0")

    prompt = system_prompt if system_prompt is not None else load_prompt()
    total = len(dataset)
    if max_rows > 0 and max_rows < total:
        indices = _balanced_indices(dataset, total, max_rows, seed)
    else:
        indices = list(range(total))

    output.parent.mkdir(parents=True, exist_ok=True)
    written = 0
    skipped = 0
    approve_count = 0
    deny_count = 0
    with output.open("w", encoding="utf-8", newline="\n") as handle:
        for index in indices:
            # pyrefly: ignore[unnecessary-type-conversion]
            row = dataset[int(index)]
            example = build_example(row, prompt, fmt)
            if example is None:
                skipped += 1
                continue
            if _row_value(row, "label").lower().strip() == "approve":
                approve_count += 1
            else:
                deny_count += 1
            # pyrefly: ignore[unused-call-result]
            handle.write(json.dumps(example, ensure_ascii=False) + "\n")
            written += 1

    return ExportStats(
        rows_written=written,
        skipped_invalid=skipped,
        total_rows=total,
        output=output,
        format=fmt,
        split=split,
        approve_count=approve_count,
        deny_count=deny_count,
    )


def _column_values(dataset: DatasetLike, key: str, total: int) -> list[str]:
    """Read one column via Arrow column access when available, else row-wise."""
    try:
        # pyrefly: ignore[bad-index]
        column = dataset[key]  # type: ignore[index]
    except (TypeError, KeyError, IndexError):
        column = [dataset[index].get(key, "") for index in range(total)]
    return ["" if value is None else str(value) for value in column]


def _balanced_indices(
    dataset: DatasetLike,
    total: int,
    max_rows: int,
    seed: int,
) -> list[int]:
    """Select a deterministic, label-balanced subset of row indices."""
    rng = random.Random(seed)
    raw_labels = _column_values(dataset, "label", total)
    texts = _column_values(dataset, "text", total)
    rationales = _column_values(dataset, "rationale", total)
    labels: dict[str, list[int]] = {"approve": [], "deny": []}
    valid: list[int] = []
    for index in range(total):
        label = raw_labels[index].lower().strip()
        # pyrefly: ignore[implicit-bool]
        if label not in labels or not texts[index] or not rationales[index].strip():
            continue
        labels[label].append(index)
        valid.append(index)
    half = max_rows // 2
    approve_n = half
    deny_n = max_rows - half
    if len(labels["approve"]) >= approve_n and len(labels["deny"]) >= deny_n:
        chosen = rng.sample(labels["approve"], approve_n) + rng.sample(
            labels["deny"], deny_n
        )
    else:
        chosen = rng.sample(valid, min(max_rows, len(valid)))
    # pyrefly: ignore[unnecessary-type-conversion]
    return sorted(int(index) for index in chosen)
