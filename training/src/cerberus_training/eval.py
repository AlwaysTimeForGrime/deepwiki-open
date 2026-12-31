"""Dataset loading, context filtering, and AnyIO-based Guardian evaluation."""

from __future__ import annotations

import json
import logging
import random
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Protocol, cast

import anyio
# pyrefly: ignore[implicit-reexport]
from datasets import load_dataset

from cerberus_training.client import Decision, GuardianClient, parse_decision
from cerberus_training.metrics import EvalRecord, compute_metrics, slice_metrics
from cerberus_training.mlflow_eval import log_evaluation_run
from cerberus_training.prompt import load_prompt
from cerberus_training.tracking import evaluation_context

LOGGER: logging.Logger = logging.getLogger(__name__)

RowCallback = Callable[[int, int | None, EvalRecord], None]


class ChatAndTokenClient(Protocol):
    """Async client interface used by the evaluator."""

    async def count_tokens(self, text: str) -> int:
        """Return the number of tokens in *text*."""
        ...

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
        """Return the raw assistant response for one prompt."""
        ...


class EvalDataset(Protocol):
    """Dataset interface required by the evaluator."""

    def __len__(self) -> int:
        """Return the number of rows in the dataset."""
        ...

    # pyrefly: ignore[explicit-any]
    def __getitem__(self, index: int) -> Mapping[str, Any]:
        """Return one row as a mapping."""
        ...


class EvalArgs(Protocol):
    """Settings consumed by :func:`run`."""

    dataset: str
    split: str
    base_url: str
    model_repo: str
    model_revision: str | None
    model: str
    sample: int
    seed: int
    max_context: int
    output_reserve: int
    template_overhead: int
    temperature: float
    top_k: int
    top_p: float
    repeat_penalty: float
    sampling_seed: int
    timeout: float
    output: Path | str
    workers: int
    mlflow_enabled: bool
    mlflow_tracking_uri: str | None
    mlflow_experiment: str
    mlflow_traces: bool
    mlflow_trace_max_rows: int
    mlflow_capture_io: bool
    mlflow_judge_enabled: bool
    mlflow_judge_max_rows: int
    mlflow_judge_seed: int
    mlflow_judge_model: str | None
    mlflow_judge_base_url: str | None
    mlflow_judge_criterion: str
    mlflow_judge_timeout_seconds: float
    mlflow_judge_max_concurrency: int
    mlflow_judge_max_input_chars: int


@dataclass
class EvalOutcome:
    """Outcome of evaluating a dataset sample."""

    records: list[EvalRecord]
    excluded_too_long: int
    excluded_invalid: int
    total_rows: int
    budget_tokens: int


@dataclass(frozen=True)
class Candidate:
    """A validated row ready for model completion."""

    index: int
    expected: str
    text: str
    category: str
    difficulty: str
    length_bucket: str
    lang: str
    tokenize_ms: float = 0.0


# pyrefly: ignore[explicit-any]
def _row_value(row: Mapping[str, Any], key: str) -> str:
    # pyrefly: ignore[explicit-any-use]
    value = row.get(key, "")
    # pyrefly: ignore[explicit-any-use]
    return "" if value is None else str(value)


# pyrefly: ignore[explicit-any]
def _candidate(index: int, row: Mapping[str, Any]) -> Candidate | None:
    expected = _row_value(row, "label").lower().strip()
    text = _row_value(row, "text")
    # pyrefly: ignore[implicit-bool]
    if expected not in ("approve", "deny") or not text:
        return None
    return Candidate(
        index=index,
        expected=expected,
        text=text,
        category=_row_value(row, "category"),
        difficulty=_row_value(row, "difficulty"),
        length_bucket=_row_value(row, "length_bucket"),
        lang=_row_value(row, "lang"),
    )


async def _evaluate_batch(
    candidates: list[Candidate],
    client: ChatAndTokenClient,
    *,
    system_prompt: str,
    temperature: float,
    top_k: int,
    top_p: float,
    repeat_penalty: float,
    sampling_seed: int,
    output_reserve: int,
    workers: int,
    on_row: RowCallback | None,
    completed: list[int],
    target: int | None,
) -> list[EvalRecord]:
    results: list[EvalRecord | None] = [None] * len(candidates)
    limiter = anyio.CapacityLimiter(workers)

    async def run_one(item: tuple[int, Candidate]) -> None:
        position, candidate = item
        async with limiter:
            started = time.perf_counter()
            error = ""
            content = ""
            try:
                # pyrefly: ignore[partially-unknown-type]
                content = await client.complete(
                    system_prompt,
                    candidate.text,
                    temperature=temperature,
                    max_tokens=output_reserve,
                    top_k=top_k,
                    top_p=top_p,
                    repeat_penalty=repeat_penalty,
                    sampling_seed=sampling_seed,
                )
            except Exception as exc:  # noqa: BLE001  # pylint: disable=broad-exception-caught
                error = repr(exc)
            latency_ms = (time.perf_counter() - started) * 1000

            parsed = (
                parse_decision(content)
                if not error  # pyrefly: ignore[implicit-bool]
                else Decision(decision=None, reason="", valid=False, error=error)
            )
            record = EvalRecord(
                index=candidate.index,
                expected=candidate.expected,
                predicted=parsed.decision if parsed.valid else None,
                reason=parsed.reason,
                valid=parsed.valid,
                error=parsed.error,
                latency_ms=latency_ms,
                category=candidate.category,
                difficulty=candidate.difficulty,
                length_bucket=candidate.length_bucket,
                lang=candidate.lang,
                input_text=candidate.text,
                tokenize_ms=candidate.tokenize_ms,
                completion_ms=latency_ms,
            )
            results[position] = record
            completed[0] += 1
            if on_row is not None:
                on_row(completed[0], target, record)

    async with anyio.create_task_group() as task_group:
        for position, candidate in enumerate(candidates):
            # pyrefly: ignore[unused-call-result]
            task_group.start_soon(run_one, (position, candidate))

    return [record for record in results if record is not None]


async def evaluate_dataset(
    dataset: EvalDataset,
    client: ChatAndTokenClient,
    *,
    system_prompt: str,
    sample: int = 100,
    seed: int = 2026,
    max_context: int = 2048,
    output_reserve: int = 256,
    template_overhead: int = 64,
    temperature: float = 0.5,
    top_k: int = 1,
    top_p: float = 1.0,
    repeat_penalty: float = 1.0,
    sampling_seed: int = 42,
    workers: int = 1,
    on_row: RowCallback | None = None,
) -> EvalOutcome:
    """Evaluate a loaded Hugging Face dataset against Guardian.

    Rows whose system prompt + input would exceed the llama-server context
    budget are skipped and counted in ``excluded_too_long``. Selection is
    deterministic; batches evaluate concurrently up to ``workers`` while
    returned records preserve selection order.
    """
    if workers < 1:
        raise ValueError("workers must be at least 1")

    length = len(dataset)
    # pyrefly: ignore[partially-unknown-type]
    system_tokens = await client.count_tokens(system_prompt)
    budget = max_context - output_reserve - template_overhead - system_tokens
    if budget <= 0:
        raise ValueError(
            "context budget exhausted: "
            f"max_context={max_context}, output_reserve={output_reserve}, "
            f"template_overhead={template_overhead}, system_tokens={system_tokens}"
        )
    LOGGER.info(
        "System prompt: %d tokens; input budget: %d tokens; rows available: %d",
        system_tokens,
        budget,
        length,
    )

    indices = list(range(length))
    random.Random(seed).shuffle(indices)

    target = sample if sample > 0 else None
    batch_limit = max(workers * 4, 1)
    records: list[EvalRecord] = []
    pending: list[Candidate] = []
    selected = 0
    excluded_too_long = 0
    excluded_invalid = 0
    completed = [0]

    async def flush_pending() -> None:
        nonlocal pending
        # pyrefly: ignore[implicit-bool]
        if not pending:
            return
        records.extend(
            await _evaluate_batch(
                pending,
                client,
                system_prompt=system_prompt,
                temperature=temperature,
                top_k=top_k,
                top_p=top_p,
                repeat_penalty=repeat_penalty,
                sampling_seed=sampling_seed,
                output_reserve=output_reserve,
                workers=workers,
                on_row=on_row,
                completed=completed,
                target=target,
            )
        )
        pending = []

    for index in indices:
        # pyrefly: ignore[unnecessary-type-conversion]
        row = dataset[int(index)]
        # pyrefly: ignore[unnecessary-type-conversion]
        candidate = _candidate(int(index), row)
        if candidate is None:
            excluded_invalid += 1
            continue
        # pyrefly: ignore[partially-unknown-type]
        tokenize_started = time.perf_counter()
        token_count = await client.count_tokens(candidate.text)
        tokenize_ms = (time.perf_counter() - tokenize_started) * 1000
        if token_count > budget:
            excluded_too_long += 1
            continue
        pending.append(replace(candidate, tokenize_ms=tokenize_ms))
        selected += 1
        if len(pending) >= batch_limit or (target is not None and selected >= target):
            await flush_pending()
            if target is not None and selected >= target:
                break
    await flush_pending()

    return EvalOutcome(
        records=records,
        excluded_too_long=excluded_too_long,
        excluded_invalid=excluded_invalid,
        total_rows=length,
        budget_tokens=budget,
    )


def summarize(outcome: EvalOutcome) -> dict[str, object]:
    """Return the summary metrics and slices for *outcome*."""
    metrics = compute_metrics(outcome.records)
    metrics["excluded_too_long"] = outcome.excluded_too_long
    metrics["excluded_invalid"] = outcome.excluded_invalid
    metrics["total_rows"] = outcome.total_rows
    metrics["budget_tokens"] = outcome.budget_tokens
    metrics["slices"] = slice_metrics(outcome.records)
    return metrics


def write_outputs(output_dir: Path, outcome: EvalOutcome) -> dict[str, object]:
    """Write ``summary.json`` and ``rows.jsonl`` under *output_dir*."""
    output_dir.mkdir(parents=True, exist_ok=True)
    summary = summarize(outcome)
    summary_path = output_dir / "summary.json"
    rows_path = output_dir / "rows.jsonl"
    # pyrefly: ignore[unused-call-result]
    summary_path.write_text(
        json.dumps(summary, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    with rows_path.open("w", encoding="utf-8", newline="\n") as handle:
        for record in outcome.records:
            # pyrefly: ignore[unused-call-result]
            handle.write(json.dumps(record.to_json(), ensure_ascii=False) + "\n")
    LOGGER.info("Wrote %s", summary_path)
    LOGGER.info("Wrote %s", rows_path)
    return summary


def load_eval_dataset(dataset_id: str, split: str = "train") -> EvalDataset:
    """Load a Hugging Face dataset split."""
    LOGGER.info("Loading dataset %s (split=%s) ...", dataset_id, split)
    started = time.perf_counter()
    dataset = cast(EvalDataset, load_dataset(dataset_id, split=split))
    LOGGER.info(
        "Loaded %d rows in %.1fs",
        len(dataset),
        time.perf_counter() - started,
    )
    return dataset


async def _run_async(
    args: EvalArgs,
    *,
    client: ChatAndTokenClient | None,
    dataset: EvalDataset | None,
    on_row: RowCallback | None,
) -> dict[str, object]:
    if dataset is None:
        dataset = load_eval_dataset(args.dataset, args.split)
    owns_client = client is None
    if client is None:
        client = GuardianClient(
            args.base_url,
            model=args.model,
            timeout=args.timeout,
        )
    try:
        system_prompt = load_prompt()
        outcome = await evaluate_dataset(
            dataset,
            client,
            system_prompt=system_prompt,
            sample=args.sample,
            seed=args.seed,
            max_context=args.max_context,
            output_reserve=args.output_reserve,
            template_overhead=args.template_overhead,
            temperature=args.temperature,
            top_k=args.top_k,
            top_p=args.top_p,
            repeat_penalty=args.repeat_penalty,
            sampling_seed=args.sampling_seed,
            workers=args.workers,
            on_row=on_row,
        )
        summary = write_outputs(Path(args.output), outcome)
        try:
            with evaluation_context(outcome.records, system_prompt):
                run_id = log_evaluation_run(args, summary, Path(args.output))
        except Exception as exc:  # pylint: disable=broad-exception-caught
            LOGGER.warning("MLflow logging failed: %s", exc)
        else:
            # pyrefly: ignore[implicit-bool]
            if run_id:
                LOGGER.info("MLflow run: %s", run_id)
        return summary
    finally:
        if owns_client and isinstance(client, GuardianClient):
            # pyrefly: ignore[partially-unknown-type]
            await client.aclose()


def run(
    args: EvalArgs,
    *,
    client: ChatAndTokenClient | None = None,
    dataset: EvalDataset | None = None,
    on_row: RowCallback | None = None,
) -> dict[str, object]:
    """Run an evaluation and write its outputs using AnyIO."""
    return anyio.run(
        # pyrefly: ignore[partially-unknown-type, bad-argument-type]
        lambda: _run_async(
            args,
            client=client,
            dataset=dataset,
            on_row=on_row,
        )
    )
