"""Deterministic, provider-free evaluation of generated answers."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from ..models import MetricResult

_CITATION_RE = re.compile(r"(?<![A-Za-z0-9_])(?P<file>[A-Za-z0-9_./\\-]+):(?P<start>\d+)(?:-(?P<end>\d+))?(?!\d)")
_METRIC_NAMES = (
    "citation_presence",
    "citation_validity",
    "unsupported_citations",
    "cited_symbol_coverage",
)


def _citation(record: Mapping[str, Any]) -> tuple[str, int, int]:
    file = str(record.get("file", record.get("path", ""))).replace("\\", "/")
    start = int(record.get("start", record.get("start_line", 0)))
    end = int(record.get("end", record.get("end_line", start)))
    return file, start, end


def extract_citations(answer: str) -> tuple[dict[str, Any], ...]:
    """Extract stable file/line citation records from answer text."""
    return tuple(
        {"file": match.group("file").replace("\\", "/"), "start": int(match.group("start")), "end": int(match.group("end") or match.group("start"))}
        for match in _CITATION_RE.finditer(answer)
    )


def _context_ranges(cached_context: Mapping[str, Any] | Iterable[Mapping[str, Any]]) -> dict[str, tuple[tuple[int, int], ...]]:
    ranges: dict[str, list[tuple[int, int]]] = {}
    if isinstance(cached_context, Mapping):
        records: Iterable[tuple[str, Any]] = ((str(key), value) for key, value in cached_context.items())
    else:
        records = ((str(record.get("file", record.get("path", ""))), record) for record in cached_context)
    for raw_file, value in records:
        file = str(raw_file).replace("\\", "/")
        if isinstance(value, Mapping):
            if "line_count" in value:
                ranges.setdefault(file, []).append((1, int(value["line_count"])))
            elif "start" in value or "start_line" in value:
                start = int(value.get("start", value.get("start_line", 0)))
                end = int(value.get("end", value.get("end_line", start)))
                ranges.setdefault(file, []).append((start, end))
            elif "text" in value:
                ranges.setdefault(file, []).append((1, len(str(value["text"]).splitlines())))
        elif isinstance(value, str):
            ranges.setdefault(file, []).append((1, len(value.splitlines())))
    return {file: tuple(values) for file, values in ranges.items()}


def _context_text(cached_context: str | Mapping[str, Any] | Iterable[Mapping[str, Any]]) -> str:
    if isinstance(cached_context, str):
        return cached_context
    if isinstance(cached_context, Mapping):
        values = cached_context.values()
    else:
        values = cached_context
    parts: list[str] = []
    for value in values:
        if isinstance(value, Mapping) and "text" in value:
            parts.append(str(value["text"]))
        elif isinstance(value, str):
            parts.append(value)
    return "\n".join(parts)


def _in_context(citation: tuple[str, int, int], ranges: Mapping[str, Sequence[tuple[int, int]]]) -> bool:
    file, start, end = citation
    return any(low <= start <= end <= high for low, high in ranges.get(file, ()))


def unsupported_citation_count(
    answer: str, cached_context: Mapping[str, Any] | Iterable[Mapping[str, Any]]
) -> int:
    """Count citations that do not resolve to a line range in cached context."""
    ranges = _context_ranges(cached_context)
    return sum(not _in_context(_citation(citation), ranges) for citation in extract_citations(answer))


def cited_symbol_coverage(
    answer: str,
    cached_context: str | Mapping[str, Any] | Iterable[Mapping[str, Any]],
    expected_symbols: Iterable[Mapping[str, Any]],
) -> dict[str, Any]:
    """Report expected symbols present in both context and generated prose."""
    context_text = _context_text(cached_context)
    answer_names = 0
    context_only = 0
    missing_context = 0
    covered = 0
    expected = 0
    for record in expected_symbols:
        name = str(record.get("name", record.get("symbol", "")))
        if not name:
            continue
        expected += 1
        context_has = bool(re.search(rf"(?<![A-Za-z0-9_]){re.escape(name)}(?![A-Za-z0-9_])", context_text))
        answer_has = bool(re.search(rf"(?<![A-Za-z0-9_]){re.escape(name)}(?![A-Za-z0-9_])", answer))
        if context_has and answer_has:
            covered += 1
        elif context_has:
            context_only += 1
        else:
            missing_context += 1
        answer_names += int(answer_has)
    return {
        "covered": covered,
        "expected": expected,
        "coverage": covered / expected if expected else 1.0,
        "context_only": context_only,
        "missing_context": missing_context,
    }


class GenerationEvaluator:
    """Evaluate cached generation records without LLM, provider, or network calls."""

    name = "generation"

    def evaluate(
        self,
        answer: str,
        *,
        expected_symbols: Iterable[Mapping[str, Any]],
        expected_citations: Iterable[Mapping[str, Any]],
        cached_context: str | Mapping[str, Any] | Iterable[Mapping[str, Any]],
    ) -> MetricResult:
        citations = extract_citations(answer)
        expected = tuple(_citation(record) for record in expected_citations)
        context = cached_context
        if not isinstance(context, (str, Mapping, Sequence)):
            context = tuple(context)
        ranges = _context_ranges(context) if not isinstance(context, str) else {}
        valid = sum(_citation(citation) in expected for citation in citations)
        symbol = cited_symbol_coverage(answer, context, expected_symbols)
        values = {
            "citation_presence": min(len(citations) / len(expected), 1.0) if expected else float(not citations),
            "citation_validity": valid / len(citations) if citations else 0.0,
            "unsupported_citations": float(sum(not _in_context(_citation(citation), ranges) for citation in citations)) if ranges else 0.0,
            "cited_symbol_coverage": float(symbol["coverage"]),
        }
        return MetricResult(metrics=values, per_query={"generation": values})

    def evaluate_many(self, rows: Sequence[Mapping[str, Any]]) -> MetricResult:
        """Aggregate rows in input order using arithmetic means."""
        per_query: dict[str, dict[str, float]] = {}
        for index, row in enumerate(rows):
            result = self.evaluate(
                str(row.get("answer", "")),
                expected_symbols=row.get("expected_symbols", ()),
                expected_citations=row.get("expected_citations", ()),
                cached_context=row.get("cached_context", {}),
            )
            per_query[str(index)] = result.metrics
        if not per_query:
            return MetricResult(metrics={}, per_query={})
        return MetricResult(
            metrics={name: sum(values[name] for values in per_query.values()) / len(per_query) for name in _METRIC_NAMES},
            per_query=per_query,
        )


def evaluate_generation(
    answer: str,
    *,
    expected_symbols: Iterable[Mapping[str, Any]],
    expected_citations: Iterable[Mapping[str, Any]],
    cached_context: str | Mapping[str, Any] | Iterable[Mapping[str, Any]],
) -> MetricResult:
    return GenerationEvaluator().evaluate(
        answer,
        expected_symbols=expected_symbols,
        expected_citations=expected_citations,
        cached_context=cached_context,
    )


__all__ = [
    "GenerationEvaluator",
    "cited_symbol_coverage",
    "evaluate_generation",
    "extract_citations",
    "unsupported_citation_count",
]
