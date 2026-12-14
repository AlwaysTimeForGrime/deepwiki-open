import json

from cerberus_bench.report import StageReport
from cerberus_bench_cli.summary import format_summary, summary_payload


def _stages() -> tuple[StageReport, ...]:
    return (
        StageReport(
            name="retrieve",
            metrics={"recall@5": 0.94, "mrr": 0.882},
            intervals={"recall@5": (0.904, 0.968)},
            per_query={"q1": {"recall@5": 1.0}},
            usage={"cost_usd": 0.195},
            duration_ms=12400,
        ),
        StageReport(
            name="rerank",
            metrics={"recall@5": 0.96, "mrr": 0.898},
            intervals={"recall@5": (0.93, 0.98)},
            per_query={"q1": {"recall@5": 1.0}},
            usage={"cost_usd": 0.02},
            duration_ms=3100,
            details={"baseline": {"recall@5": 0.94}},
        ),
    )


def test_summary_is_one_line_per_stage() -> None:
    lines = format_summary(_stages()).splitlines()

    assert len(lines) == 2
    assert lines[0].startswith("retrieve |")
    assert lines[1].startswith("rerank")


def test_summary_uses_headline_metrics_and_no_per_query() -> None:
    text = format_summary(_stages())

    assert "recall@5" in text
    assert "mrr" in text
    assert "0.195" in text
    assert "q1" not in text
    assert "per_query" not in text


def test_rerank_summary_reports_delta() -> None:
    text = format_summary(_stages())

    assert "+0.020 recall@5" in text


def test_summary_payload_is_compact() -> None:
    payload = summary_payload(_stages())

    assert [item["stage"] for item in payload] == ["retrieve", "rerank"]
    assert set(payload[0]) == {"stage", "metrics", "intervals", "usage", "duration_ms"}
    assert "per_query" not in payload[0]


def test_summary_omits_interval_when_absent() -> None:
    stage = StageReport(name="retrieve", metrics={"recall@5": 0.94})

    text = format_summary((stage,))

    assert "recall@5 0.940" in text
    assert "[" not in text


def test_rerank_summary_skips_delta_when_baseline_is_none() -> None:
    stage = StageReport(
        name="rerank",
        metrics={"recall@5": 0.96},
        details={"baseline": {"recall@5": None}},
    )

    text = format_summary((stage,))

    assert "recall@5 0.960" in text
    assert "+" not in text


def test_summary_without_metrics_keeps_one_line() -> None:
    stage = StageReport(name="dry-run", metrics={})

    assert format_summary((stage,)) == "dry-run | 0.0s"


def test_summary_payload_encodes_intervals_as_lists() -> None:
    payload = summary_payload(_stages())

    assert payload[0]["intervals"]["recall@5"] == [0.904, 0.968]


def test_empty_summary_has_no_lines() -> None:
    assert format_summary(()) == ""


def test_non_finite_numbers_never_escape_summary() -> None:
    stage = StageReport(
        name="retrieve",
        metrics={"recall@5": float("nan"), "mrr": float("inf")},
        intervals={"recall@5": (float("-inf"), 0.5)},
        usage={"cost_usd": float("inf")},
        duration_ms=float("nan"),
    )

    text = format_summary((stage,))
    payload = summary_payload((stage,))

    assert text == "retrieve | recall@5 n/a [n/a,0.500] | mrr n/a | n/a"
    assert "nan" not in text.lower()
    assert "inf" not in text.lower()
    assert payload[0]["metrics"] == {"recall@5": None, "mrr": None}
    assert payload[0]["intervals"] == {"recall@5": [None, 0.5]}
    assert payload[0]["usage"] == {"cost_usd": None}
    assert payload[0]["duration_ms"] is None
    encoded = json.dumps(payload, allow_nan=False)
    assert "NaN" not in encoded
    assert "Infinity" not in encoded
