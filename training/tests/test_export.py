"""Tests for supervised fine-tuning dataset export."""

import json
from pathlib import Path

import pytest

from cerberus_training.export import (
    ExportFormat,
    build_example,
    export_training_dataset,
)


class FakeDataset:
    """Small in-memory dataset for export tests."""

    def __init__(self, rows: list[dict[str, object]]) -> None:
        self.rows = rows

    def __len__(self) -> int:
        return len(self.rows)

    def __getitem__(self, index: int) -> dict[str, object]:
        return self.rows[index]


def rows() -> list[dict[str, object]]:
    return [
        {
            "label": "approve",
            "text": "USER TEXT ONE",
            "rationale": "Routine requested work.",
        },
        {
            "label": "DENY",
            "text": "USER TEXT TWO",
            "rationale": "Unauthorized destructive call.",
        },
        {"label": "maybe", "text": "USER TEXT THREE", "rationale": "Bad label."},
        {"label": "approve", "text": "USER TEXT FOUR", "rationale": "   "},
    ]


def test_build_messages_example_keeps_reason_before_decision() -> None:
    """The assistant target uses reason then decision with exact system prompt."""
    example = build_example(rows()[0], "SYSTEM PROMPT", ExportFormat.MESSAGES)
    assert example is not None
    messages = example["messages"]
    assert [message["role"] for message in messages] == ["system", "user", "assistant"]
    assert messages[0]["content"] == "SYSTEM PROMPT"
    assert messages[1]["content"] == "USER TEXT ONE"
    target = json.loads(messages[2]["content"])
    assert list(target) == ["reason", "decision"]
    assert target == {"reason": "Routine requested work.", "decision": "approve"}


def test_build_prompt_completion_example() -> None:
    """SageMaker format 2 uses system/prompt/completion fields."""
    example = build_example(rows()[1], "SYSTEM PROMPT", ExportFormat.PROMPT_COMPLETION)
    assert example is not None
    assert example["system"] == "SYSTEM PROMPT"
    assert example["prompt"] == "USER TEXT TWO"
    target = json.loads(example["completion"])
    assert target["decision"] == "deny"


def test_export_messages_and_skip_invalid(tmp_path: Path) -> None:
    """Invalid rows are skipped and valid rows are written as JSONL."""
    output = tmp_path / "train.jsonl"
    stats = export_training_dataset(
        FakeDataset(rows()),
        output=output,
        fmt=ExportFormat.MESSAGES,
        system_prompt="SYSTEM PROMPT",
    )
    assert stats.rows_written == 2
    assert stats.skipped_invalid == 2
    assert stats.total_rows == 4
    assert stats.approve_count == 1
    assert stats.deny_count == 1
    lines = output.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    first = json.loads(lines[0])
    assert first["messages"][0]["content"] == "SYSTEM PROMPT"


def test_export_prompt_completion(tmp_path: Path) -> None:
    """SageMaker format 2 export writes the expected JSONL shape."""
    output = tmp_path / "sagemaker.jsonl"
    stats = export_training_dataset(
        FakeDataset(rows()),
        output=output,
        fmt=ExportFormat.PROMPT_COMPLETION,
        system_prompt="SYSTEM PROMPT",
    )
    assert stats.rows_written == 2
    first = json.loads(output.read_text(encoding="utf-8").splitlines()[0])
    assert set(first) == {"system", "prompt", "completion"}


def test_export_max_rows_is_deterministic(tmp_path: Path) -> None:
    """The same seed produces the same sampled examples."""
    dataset = FakeDataset(rows())
    first = tmp_path / "first.jsonl"
    second = tmp_path / "second.jsonl"
    export_training_dataset(
        dataset,
        output=first,
        max_rows=1,
        seed=42,
        system_prompt="SYSTEM PROMPT",
    )
    export_training_dataset(
        dataset,
        output=second,
        max_rows=1,
        seed=42,
        system_prompt="SYSTEM PROMPT",
    )
    assert first.read_text(encoding="utf-8") == second.read_text(encoding="utf-8")


def test_export_refuses_validation_split(tmp_path: Path) -> None:
    """The validation split cannot accidentally become training data."""
    with pytest.raises(ValueError, match="validation"):
        export_training_dataset(
            FakeDataset(rows()),
            output=tmp_path / "bad.jsonl",
            split="validation",
            system_prompt="SYSTEM PROMPT",
        )


def test_export_prompt_without_optional_system_prompt(tmp_path: Path) -> None:
    """The exporter loads the bundled prompt when none is supplied."""
    output = tmp_path / "default.jsonl"
    stats = export_training_dataset(FakeDataset(rows()), output=output)
    assert stats.rows_written == 2
    first = json.loads(output.read_text(encoding="utf-8").splitlines()[0])
    assert "PROPOSED TOOL CALL" in first["messages"][0]["content"]


def test_export_max_rows_is_label_balanced(tmp_path: Path) -> None:
    """A subset export balances approve and deny examples."""
    data = [
        {
            "label": "approve" if index % 2 == 0 else "deny",
            "text": f"TEXT {index}",
            "rationale": "Reason.",
        }
        for index in range(20)
    ]
    output = tmp_path / "balanced.jsonl"
    stats = export_training_dataset(
        FakeDataset(data),
        output=output,
        max_rows=10,
        seed=2026,
    )
    assert stats.rows_written == 10
    assert stats.approve_count == 5
    assert stats.deny_count == 5


def test_build_example_rejects_unknown_format() -> None:
    with pytest.raises(ValueError):
        build_example(rows()[0], "SYSTEM PROMPT", "unknown-format")  # type: ignore[arg-type]
