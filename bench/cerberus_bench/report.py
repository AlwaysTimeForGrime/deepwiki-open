"""Pure report model and MyST renderer for benchmark runs."""

from __future__ import annotations

import json
import math
import os
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

__all__ = [
    "BenchmarkReport",
    "QueryInfo",
    "ReportProvenance",
    "StageReport",
    "render_myst",
    "write_report",
]

_DESCRIPTION = (
    "Benchmark metrics, configuration, provenance, and limitations for one run."
)

_METRIC_DEFINITIONS: dict[str, str] = {
    "recall@k": "Share of queries whose target span overlaps a top-k retrieved chunk.",
    "first_line_recall@k": (
        "Share of queries whose target start line is inside a top-k retrieved chunk."
    ),
    "mrr": "Mean reciprocal rank of the first strict hit.",
    "line_purity@k": "Share of retrieved lines that belong to the target span.",
    "token_purity@k": "Share of retrieved tokens that belong to the target span.",
    "coverage@k": (
        "Share of target-span lines present anywhere in the top-k retrieved set."
    ),
    "hit_line_purity@k": (
        "Line purity conditional on the retrieved set containing the target."
    ),
    "hit_token_purity@k": (
        "Token purity conditional on the retrieved set containing the target."
    ),
    "citation_presence": (
        "Share of expected citations present in the generated answer."
    ),
    "citation_validity": (
        "Share of emitted citations that match the expected citation set."
    ),
    "unsupported_citations": (
        "Number of emitted citations outside the cached context."
    ),
    "cited_symbol_coverage": (
        "Share of expected symbols present in both the context and the generated answer."
    ),
}


@dataclass(frozen=True)
class StageReport:
    """Metrics and provenance for one benchmark stage."""

    name: str
    metrics: Mapping[str, float]
    intervals: Mapping[str, tuple[float, float]] = field(default_factory=dict)
    per_query: Mapping[str, Mapping[str, float]] = field(default_factory=dict)
    query_evidence: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
    usage: Mapping[str, float] = field(default_factory=dict)
    duration_ms: float = 0.0
    details: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ReportProvenance:
    """Identity of the repository, inputs, and toolchain for one run."""

    repo_path: str
    repo_revision: str | None
    repo_dirty: bool | None
    questions_digest: str | None
    bench_version: str
    python_version: str
    generated_at: str


@dataclass(frozen=True)
class QueryInfo:
    """Identity and target for one query in the per-query appendix."""

    query_id: str
    text: str
    file: str
    start_line: int
    end_line: int


@dataclass(frozen=True)
class BenchmarkReport:
    """Self-contained description of one benchmark run."""

    title: str
    run_id: str
    provenance: ReportProvenance
    config: Mapping[str, Any]
    stages: Sequence[StageReport]
    limitations: Sequence[str]
    queries: Mapping[str, QueryInfo] = field(default_factory=dict)
    schema_version: int = 1


def _repo_name(repo_path: str) -> str:
    normalized = repo_path.replace("\\", "/").rstrip("/")
    name = normalized.rsplit("/", 1)[-1]
    return name or repo_path


def _jsonable(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    return str(value)


def _display(value: Any) -> str:
    if value is None:
        return "n/a"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        return repr(value) if math.isfinite(value) else "n/a"
    if isinstance(value, Mapping):
        return json.dumps(_jsonable(value), ensure_ascii=False, sort_keys=True)
    if isinstance(value, (list, tuple)):
        return json.dumps(_jsonable(value), ensure_ascii=False)
    return str(value)


def _cell(value: Any) -> str:
    text = value if isinstance(value, str) else _display(value)
    return (
        text.replace("|", "\\|")
        .replace("\r\n", "<br>")
        .replace("\n", "<br>")
        .replace("\r", "<br>")
    )


def _metric(value: Any) -> str:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return _cell(value)
    if isinstance(value, float) and not math.isfinite(value):
        return "n/a"
    return f"{float(value):.3f}"


def _interval(value: tuple[float, float] | None) -> str:
    if value is None:
        return "n/a"
    low, high = value
    return f"[{_metric(low)}, {_metric(high)}]"


def _table(headers: Sequence[str], rows: Sequence[Sequence[str]]) -> str:
    lines = [
        "| " + " | ".join(headers) + " |",
        "| " + " | ".join("---" for _ in headers) + " |",
    ]
    lines.extend("| " + " | ".join(row) + " |" for row in rows)
    return "\n".join(lines)


def _usage(usage: Mapping[str, float]) -> str:
    if not usage:
        return "none"
    return ", ".join(f"{key}={_display(value)}" for key, value in sorted(usage.items()))


def _yaml_string(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def _yaml_optional_string(value: str | None) -> str:
    return "null" if value is None else _yaml_string(value)


def _yaml_bool(value: bool | None) -> str:
    if value is None:
        return "null"
    return "true" if value else "false"


def _front_matter(report: BenchmarkReport) -> str:
    provenance = report.provenance
    stage_names = [stage.name for stage in report.stages]
    return "\n".join(
        [
            "---",
            f"title: {_yaml_string(report.title)}",
            f"description: {_yaml_string(_DESCRIPTION)}",
            f"date: {_yaml_string(provenance.generated_at)}",
            f"run_id: {_yaml_string(report.run_id)}",
            f"repo: {_yaml_string(_repo_name(provenance.repo_path))}",
            f"revision: {_yaml_optional_string(provenance.repo_revision)}",
            f"dirty: {_yaml_bool(provenance.repo_dirty)}",
            f"stages: {json.dumps(stage_names, ensure_ascii=False)}",
            f"schema_version: {report.schema_version}",
            "---",
        ]
    )


def _summary_section(report: BenchmarkReport) -> str:
    rows: list[list[str]] = []
    for stage in report.stages:
        for metric, value in stage.metrics.items():
            rows.append(
                [
                    _cell(stage.name),
                    _cell(metric),
                    _metric(value),
                    _interval(stage.intervals.get(metric)),
                ]
            )
    body = (
        _table(["Stage", "Metric", "Value", "Interval"], rows)
        if rows
        else "No stage metrics were recorded."
    )
    return "## Summary\n\n" + body


def _configuration_section(report: BenchmarkReport) -> str:
    if not report.config:
        return "## Configuration\n\nNo configuration was recorded."
    rows = [[_cell(key), _cell(value)] for key, value in report.config.items()]
    return "## Configuration\n\n" + _table(["Key", "Value"], rows)


def _provenance_section(report: BenchmarkReport) -> str:
    provenance = report.provenance
    rows = [
        ["Repository", _cell(provenance.repo_path)],
        ["Revision", _cell(provenance.repo_revision)],
        ["Dirty", _cell(provenance.repo_dirty)],
        ["Questions digest", _cell(provenance.questions_digest)],
        ["Bench version", _cell(provenance.bench_version)],
        ["Python version", _cell(provenance.python_version)],
        ["Generated at", _cell(provenance.generated_at)],
    ]
    return "## Provenance\n\n" + _table(["Field", "Value"], rows)


def _stage_results_section(report: BenchmarkReport) -> str:
    if not report.stages:
        return "## Stage results\n\nNo stages were run."

    subsections: list[str] = []
    for stage in report.stages:
        rows = [
            [
                _cell(metric),
                _metric(value),
                _interval(stage.intervals.get(metric)),
            ]
            for metric, value in stage.metrics.items()
        ]
        parts = [
            f"### {stage.name}",
            _table(["Metric", "Value", "Interval"], rows)
            if rows
            else "No metrics were recorded.",
            f"Usage: {_usage(stage.usage)}",
            f"Duration: {stage.duration_ms / 1000.0:.3f} s",
        ]
        if stage.details:
            detail_rows = [
                [_cell(key), _cell(value)] for key, value in stage.details.items()
            ]
            parts.extend(["Details:", _table(["Key", "Value"], detail_rows)])
        subsections.append("\n\n".join(parts))
    return "## Stage results\n\n" + "\n\n".join(subsections)


def _per_query_section(report: BenchmarkReport) -> str:
    subsections: list[str] = []
    prior_evidence: Mapping[str, Mapping[str, Any]] = {}
    for stage in report.stages:
        if not stage.per_query:
            continue
        evidence_for_stage = stage.query_evidence or prior_evidence
        metric_columns = sorted(
            {metric for metrics in stage.per_query.values() for metric in metrics}
        )
        columns = ["Query", "Text", "Target", "Rank", "Result", *metric_columns]
        rows = []
        for query in sorted(stage.per_query, key=str):
            info = report.queries.get(query)
            evidence = evidence_for_stage.get(query, {})
            rows.append(
                [
                    _cell(query),
                    _cell(info.text if info is not None else ""),
                    _cell(
                        f"{info.file}:{info.start_line}-{info.end_line}"
                        if info is not None
                        else ""
                    ),
                    _cell(evidence.get("rank", "")),
                    _cell(evidence.get("hit", "")),
                    *[
                        _metric(stage.per_query[query].get(metric))
                        if metric in stage.per_query[query]
                        else "n/a"
                        for metric in metric_columns
                    ],
                ]
            )
        subsections.append(
            f"### {stage.name}\n\n"
            + _table([_cell(column) for column in columns], rows)
        )
        if stage.query_evidence:
            prior_evidence = stage.query_evidence
    body = (
        "\n\n".join(subsections)
        if subsections
        else "No per-query metrics were recorded."
    )
    return "## Per-query appendix\n\n" + body


def _metric_definitions_section() -> str:
    rows = [
        [_cell(name), _cell(definition)]
        for name, definition in sorted(_METRIC_DEFINITIONS.items())
    ]
    return "## Metric definitions\n\n" + _table(["Metric", "Definition"], rows)


def _limitations_section(report: BenchmarkReport) -> str:
    if report.limitations:
        body = "\n".join(f"- {item}" for item in report.limitations)
    else:
        body = "None recorded."
    return "## Limitations\n\n" + body


def _stage_payload(stage: StageReport) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "name": stage.name,
        "metrics": dict(stage.metrics),
        "intervals": dict(stage.intervals),
        "usage": dict(stage.usage),
        "duration_ms": float(stage.duration_ms),
    }
    if stage.details:
        payload["details"] = dict(stage.details)
    return payload


def _machine_readable_section(report: BenchmarkReport) -> str:
    payload = {
        "schema_version": report.schema_version,
        "run_id": report.run_id,
        "title": report.title,
        "stages": [_stage_payload(stage) for stage in report.stages],
    }
    encoded = json.dumps(
        _jsonable(payload),
        ensure_ascii=False,
        allow_nan=False,
        indent=2,
        sort_keys=True,
    )
    return "## Machine-readable summary\n\n" + "```{code-block} json\n" + encoded + "\n```"


def render_myst(report: BenchmarkReport) -> str:
    """Render a report as self-contained MyST Markdown without file I/O."""
    sections = [
        _front_matter(report),
        f"# {report.title}",
        _summary_section(report),
        _metric_definitions_section(),
        _configuration_section(report),
        _provenance_section(report),
        _stage_results_section(report),
        _per_query_section(report),
        _limitations_section(report),
        _machine_readable_section(report),
    ]
    return "\n\n".join(sections) + "\n"


def write_report(path: Path, text: str) -> None:
    """Write ``text`` to ``path`` atomically, creating parent directories."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        dir=target.parent,
        prefix=f".{target.name}.",
        suffix=".tmp",
        text=True,
    )
    temporary_path = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary_path, target)
    except BaseException:
        temporary_path.unlink(missing_ok=True)
        raise
