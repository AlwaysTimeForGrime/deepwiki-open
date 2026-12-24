"""Deterministic tests for cold/warm process measurement."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from cerberus_bench.python_tool_measure import measure_command, measure_jsonl


def test_command_runs_five_fresh_processes_and_records_output(tmp_path: Path) -> None:
    report = measure_command(
        [sys.executable, "-c", "print('fresh')"],
        tmp_path,
        tooling_python=sys.executable,
    )

    assert len(report["cold"]["samples"]) == 5
    assert report["cold"]["median_elapsed_seconds"] is not None
    assert all(s["stdout"] == "fresh\n" for s in report["cold"]["samples"])
    assert report["warm"]["status"] == "unsupported"
    assert all("memory" in s for s in report["cold"]["samples"])


def test_jsonl_primes_sequence_then_measures_repeated_final_request(
    tmp_path: Path,
) -> None:
    client = tmp_path / "client.py"
    client.write_text(
        "import json, sys\n"
        "loaded = False\n"
        "for line in sys.stdin:\n"
        " r = json.loads(line)\n"
        " if r['op'] == 'load': loaded = True\n"
        " print(json.dumps({'op':r['op'],'loaded':loaded}), flush=True)\n",
        encoding="utf-8",
    )

    report = measure_jsonl(
        [sys.executable, str(client)],
        tmp_path,
        [{"op": "load"}, {"op": "references"}],
        tooling_python=sys.executable,
    )

    assert len(report["cold"]["samples"]) == 5
    assert all(
        s["responses"]
        == [{"op": "load", "loaded": True}, {"op": "references", "loaded": True}]
        for s in report["cold"]["samples"]
    )
    assert report["cold"]["samples"][0]["response"] == {
        "op": "references",
        "loaded": True,
    }
    assert report["warm"]["prime"]["status"] == "available"
    assert [s["response"] for s in report["warm"]["prime"]["samples"]] == [
        {"op": "load", "loaded": True},
        {"op": "references", "loaded": True},
    ]
    assert len(report["warm"]["samples"]) == 5
    assert all(
        s["response"] == {"op": "references", "loaded": True}
        for s in report["warm"]["samples"]
    )
    assert report["warm"]["median_elapsed_seconds"] is not None


def test_memory_unavailable_is_explicit_without_psutil_or_helper(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from cerberus_bench import python_tool_measure as measure

    monkeypatch.setattr(measure, "psutil", None)
    result = measure._cold(
        [sys.executable, "-c", "print('ok')"],
        tmp_path,
        measure._environment(None),
        None,
        5,
    )

    assert result["status"] == "available"
    assert result["memory"]["status"] == "unavailable"
    assert result["memory"]["sampled_peak_tree_working_set_bytes"] is None
    assert "psutil unavailable" in result["memory"]["errors"][0]


def test_tooling_interpreter_supplies_memory_sampler(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from cerberus_bench import python_tool_measure as measure

    monkeypatch.setattr(measure, "psutil", None)
    result = measure._cold(
        [sys.executable, "-c", "import time; time.sleep(.1)"],
        tmp_path,
        measure._environment(None),
        sys.executable,
        5,
    )

    assert result["status"] == "available"
    assert result["memory"]["status"] == "available"
    assert result["memory"]["sample_count"] > 0
    assert result["memory"]["interval_seconds"] == 0.01


def test_jsonl_bad_response_is_recorded_not_counted_as_success(tmp_path: Path) -> None:
    client = tmp_path / "bad.py"
    client.write_text(
        "import sys\nfor _ in sys.stdin: print('not-json', flush=True)\n",
        encoding="utf-8",
    )

    report = measure_jsonl(
        [sys.executable, str(client)],
        tmp_path,
        {"op": "query"},
        tooling_python=sys.executable,
        samples=1,
    )

    assert report["cold"]["status"] == "incomplete"
    assert report["cold"]["samples"][0]["status"] == "error"
    assert "JSON" in report["cold"]["samples"][0]["error"]
    assert report["warm"]["prime"]["status"] == "error"
    assert report["warm"]["samples"] == []


def test_jsonl_application_error_fails_priming_and_preserves_response(
    tmp_path: Path,
) -> None:
    client = tmp_path / "application_error.py"
    client.write_text(
        "import json, sys\n"
        "for line in sys.stdin:\n"
        " r = json.loads(line)\n"
        " if r['op'] == 'references':\n"
        "  print(json.dumps({'status':'error','error':'ambiguous definition'}), flush=True)\n"
        " else:\n"
        "  print(json.dumps({'status':'ok'}), flush=True)\n",
        encoding="utf-8",
    )

    report = measure_jsonl(
        [sys.executable, str(client)],
        tmp_path,
        [{"op": "load"}, {"op": "references"}],
        tooling_python=sys.executable,
        samples=2,
    )

    assert report["cold"]["status"] == "incomplete"
    assert all(s["status"] == "error" for s in report["cold"]["samples"])
    assert all(
        s["response"] == {"status": "error", "error": "ambiguous definition"}
        for s in report["cold"]["samples"]
    )
    assert report["warm"]["prime"]["status"] == "error"
    assert report["warm"]["prime"]["error"] == "ambiguous definition"
    assert (
        report["warm"]["prime"]["samples"][-1]["stdout"].strip()
        == '{"status": "error", "error": "ambiguous definition"}'
    )
    assert report["warm"]["samples"] == []
