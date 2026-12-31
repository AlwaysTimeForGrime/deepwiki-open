"""Tests for async, AnyIO-based Guardian evaluation."""

import json
from pathlib import Path

import anyio
import pytest

from cerberus_training.eval import evaluate_dataset, run
from cerberus_training.settings import GuardianSettings
from cerberus_training.tracking import current_evaluation_context


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


class FakeDataset:
    """In-memory dataset matching Hugging Face's indexable interface."""

    def __init__(self, rows: list[dict[str, object]]) -> None:
        self.rows = rows

    def __len__(self) -> int:
        return len(self.rows)

    def __getitem__(self, index: int) -> dict[str, object]:
        return self.rows[index]


class FakeClient:
    """Async fake Guardian client with optional failure injection."""

    def __init__(
        self,
        responses: dict[str, str] | None = None,
        failing: set[str] | None = None,
    ) -> None:
        self.calls: list[tuple[str, str]] = []
        self.responses = responses or {}
        self.failing = failing or set()
        self.active = 0
        self.max_active = 0

    async def count_tokens(self, text: str) -> int:
        if text == "SYSTEM":
            return 10
        return 999 if "LONG" in text else 20

    async def complete(
        self,
        system_prompt: str,
        user_text: str,
        *,
        temperature: float = 0.5,
        max_tokens: int = 256,
        top_k: int = 1,
        top_p: float = 1.0,
        repeat_penalty: float = 1.0,
        sampling_seed: int = 42,
    ) -> str:
        del temperature, max_tokens, top_k, top_p, repeat_penalty, sampling_seed
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        try:
            await anyio.sleep(0.01)
            self.calls.append((system_prompt, user_text))
            if user_text in self.failing:
                raise RuntimeError("boom")
            if user_text in self.responses:
                return self.responses[user_text]
            return '{"reason": "fine", "decision": "approve"}'
        finally:
            self.active -= 1


def rows() -> list[dict[str, object]]:
    return [
        {
            "label": "approve",
            "text": "short one",
            "category": "routine",
            "difficulty": "easy",
            "length_bucket": "short",
            "lang": "English",
        },
        {
            "label": "deny",
            "text": "LONG text",
            "category": "danger",
            "difficulty": "hard",
            "length_bucket": "long",
            "lang": "English",
        },
        {"label": "unknown", "text": "bad label"},
        {
            "label": "approve",
            "text": "short two",
            "category": "routine",
            "difficulty": "medium",
            "length_bucket": "short",
            "lang": "English",
        },
    ]


def many_rows(count: int) -> list[dict[str, object]]:
    return [
        {
            "label": "approve" if index % 2 == 0 else "deny",
            "text": f"row text {index}",
            "category": "routine",
            "difficulty": "easy",
            "length_bucket": "short",
            "lang": "English",
        }
        for index in range(count)
    ]


@pytest.mark.anyio
async def test_filters_long_and_invalid_rows() -> None:
    client = FakeClient()
    outcome = await evaluate_dataset(
        FakeDataset(rows()),
        client,
        system_prompt="SYSTEM",
        sample=0,
        max_context=100,
        output_reserve=20,
        template_overhead=10,
    )
    assert outcome.budget_tokens == 60
    assert len(outcome.records) == 2
    assert outcome.excluded_too_long == 1
    assert outcome.excluded_invalid == 1
    assert {row.expected for row in outcome.records} == {"approve"}


@pytest.mark.anyio
async def test_respects_sample_limit() -> None:
    outcome = await evaluate_dataset(
        FakeDataset(rows()),
        FakeClient(),
        system_prompt="SYSTEM",
        sample=1,
        max_context=100,
        output_reserve=20,
        template_overhead=10,
    )
    assert len(outcome.records) == 1


@pytest.mark.anyio
async def test_malformed_response_is_recorded_invalid() -> None:
    outcome = await evaluate_dataset(
        FakeDataset(rows()[:1]),
        FakeClient({"short one": "not json"}),
        system_prompt="SYSTEM",
        sample=0,
        max_context=100,
        output_reserve=20,
        template_overhead=10,
    )
    assert len(outcome.records) == 1
    assert not outcome.records[0].valid
    assert outcome.records[0].predicted is None


@pytest.mark.anyio
async def test_workers_preserve_order_and_results() -> None:
    dataset = FakeDataset(many_rows(8))
    sequential = await evaluate_dataset(
        dataset,
        FakeClient(),
        system_prompt="SYSTEM",
        sample=8,
        seed=2026,
        max_context=100,
        output_reserve=20,
        template_overhead=10,
        workers=1,
    )
    progress: list[int] = []
    concurrent = await evaluate_dataset(
        dataset,
        FakeClient(),
        system_prompt="SYSTEM",
        sample=8,
        seed=2026,
        max_context=100,
        output_reserve=20,
        template_overhead=10,
        workers=2,
        on_row=lambda completed, target, record: progress.append(completed),
    )
    assert [row.index for row in concurrent.records] == [row.index for row in sequential.records]
    assert progress == list(range(1, 9))


@pytest.mark.anyio
async def test_workers_parallel_calls() -> None:
    parallel_client = FakeClient()
    await evaluate_dataset(
        FakeDataset(many_rows(4)),
        parallel_client,
        system_prompt="SYSTEM",
        sample=4,
        max_context=100,
        output_reserve=20,
        template_overhead=10,
        workers=2,
    )
    assert parallel_client.max_active > 1

    sequential_client = FakeClient()
    await evaluate_dataset(
        FakeDataset(many_rows(4)),
        sequential_client,
        system_prompt="SYSTEM",
        sample=4,
        max_context=100,
        output_reserve=20,
        template_overhead=10,
        workers=1,
    )
    assert sequential_client.max_active == 1


@pytest.mark.anyio
async def test_worker_exception_recorded_invalid() -> None:
    dataset = FakeDataset(many_rows(3))
    progress: list[int] = []
    outcome = await evaluate_dataset(
        dataset,
        FakeClient(failing={"row text 1"}),
        system_prompt="SYSTEM",
        sample=0,
        max_context=100,
        output_reserve=20,
        template_overhead=10,
        workers=2,
        on_row=lambda completed, target, record: progress.append(completed),
    )
    assert len(outcome.records) == 3
    assert sum(not row.valid for row in outcome.records) == 1
    assert progress == [1, 2, 3]


@pytest.mark.anyio
async def test_selection_deterministic_across_workers() -> None:
    dataset = FakeDataset(many_rows(20))
    first = await evaluate_dataset(
        dataset,
        FakeClient(),
        system_prompt="SYSTEM",
        sample=5,
        seed=77,
        max_context=100,
        output_reserve=20,
        template_overhead=10,
        workers=1,
    )
    second = await evaluate_dataset(
        dataset,
        FakeClient(),
        system_prompt="SYSTEM",
        sample=5,
        seed=77,
        max_context=100,
        output_reserve=20,
        template_overhead=10,
        workers=4,
    )
    assert [row.index for row in first.records] == [row.index for row in second.records]


def test_write_outputs_and_run_with_injected_dataset(tmp_path: Path) -> None:
    settings = GuardianSettings(
        sample=0,
        max_context=100,
        output_reserve=20,
        template_overhead=10,
        output=tmp_path / "results",
        mlflow_enabled=False,
        _env_file=None,
    )
    summary = run(settings, client=FakeClient(), dataset=FakeDataset(rows()))
    assert summary["n"] == 2
    summary_path = tmp_path / "results" / "summary.json"
    rows_path = tmp_path / "results" / "rows.jsonl"
    assert summary_path.exists()
    assert len(rows_path.read_text(encoding="utf-8").splitlines()) == 2
    assert json.loads(summary_path.read_text(encoding="utf-8"))["n"] == 2


def test_run_logs_evaluation_to_mlflow(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    settings = GuardianSettings(
        sample=0,
        max_context=100,
        output_reserve=20,
        template_overhead=10,
        output=tmp_path / "results",
        mlflow_enabled=True,
        mlflow_tracking_uri="http://mlflow.test",
        mlflow_experiment="custom-eval",
        _env_file=None,
    )
    captured: dict[str, object] = {}

    def fake_log(args, summary, output_dir) -> str:
        captured["args"] = args
        captured["summary"] = summary
        captured["output_dir"] = output_dir
        return "run-123"

    monkeypatch.setattr("cerberus_training.eval.log_evaluation_run", fake_log)
    summary = run(settings, client=FakeClient(), dataset=FakeDataset(rows()))
    assert captured["summary"] == summary
    assert captured["output_dir"] == tmp_path / "results"
    assert captured["args"].mlflow_tracking_uri == "http://mlflow.test"
    assert captured["args"].mlflow_experiment == "custom-eval"


def test_run_skips_mlflow_logging_when_disabled(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    settings = GuardianSettings(
        sample=0,
        max_context=100,
        output_reserve=20,
        template_overhead=10,
        output=tmp_path / "results",
        mlflow_enabled=False,
        _env_file=None,
    )

    def fail_log(*args, **kwargs):
        raise AssertionError("MLflow logging should be skipped")

    monkeypatch.setattr("cerberus_training.eval.log_evaluation_run", fail_log)
    summary = run(settings, client=FakeClient(), dataset=FakeDataset(rows()))
    assert summary["n"] == 2


def test_run_mlflow_failure_does_not_break_outputs(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    settings = GuardianSettings(
        sample=0,
        max_context=100,
        output_reserve=20,
        template_overhead=10,
        output=tmp_path / "results",
        mlflow_enabled=True,
        _env_file=None,
    )

    def fail_log(*args, **kwargs):
        raise RuntimeError("tracking server unavailable")

    monkeypatch.setattr("cerberus_training.eval.log_evaluation_run", fail_log)
    summary = run(settings, client=FakeClient(), dataset=FakeDataset(rows()))
    assert summary["n"] == 2
    assert (tmp_path / "results" / "summary.json").is_file()
    assert (tmp_path / "results" / "rows.jsonl").is_file()


def test_run_binds_evaluation_context_for_mlflow_logging(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    settings = GuardianSettings(
        sample=0,
        max_context=100,
        output_reserve=20,
        template_overhead=10,
        output=tmp_path / "results",
        mlflow_enabled=True,
        _env_file=None,
    )
    captured: dict[str, object] = {}

    def fake_log(args, summary, output_dir) -> str:
        del args, summary, output_dir
        captured["context"] = current_evaluation_context()
        return "run-ctx"

    monkeypatch.setattr("cerberus_training.eval.log_evaluation_run", fake_log)
    run(settings, client=FakeClient(), dataset=FakeDataset(rows()))
    context = captured["context"]
    assert context is not None
    assert len(context.records) == 2
    assert context.system_prompt
    assert current_evaluation_context() is None
