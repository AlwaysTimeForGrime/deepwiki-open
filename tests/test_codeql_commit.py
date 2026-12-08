from __future__ import annotations

import json
import sys
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from codeql_commit import (
    cache_dir,
    find_run_for_sha,
    format_summary,
    load_cached_summary,
    normalize_sarif,
)

SHA = "0123456789abcdef0123456789abcdef01234567"


def sarif_payload(results: list[dict], rules: list[dict] | None = None) -> dict:
    return {
        "version": "2.1.0",
        "runs": [
            {
                "tool": {"driver": {"name": "CodeQL", "rules": rules or []}},
                "results": results,
            }
        ],
    }


class NormalizeSarifTests(unittest.TestCase):
    def test_normalizes_results_and_counts(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            python = root / "python.sarif"
            javascript = root / "javascript.sarif"
            rules = [
                {
                    "id": "py/path-injection",
                    "properties": {
                        "problem.severity": "error",
                        "security-severity": "7.5",
                    },
                }
            ]
            python.write_text(
                json.dumps(
                    sarif_payload(
                        [
                            {
                                "ruleId": "py/path-injection",
                                "message": {"text": "Path injection"},
                                "locations": [
                                    {
                                        "physicalLocation": {
                                            "artifactLocation": {
                                                "uri": "api/services/wiki/io.py"
                                            },
                                            "region": {"startLine": 34, "endLine": 36},
                                        }
                                    }
                                ],
                            },
                            {
                                "ruleId": "py/path-injection",
                                "message": {"text": "Path injection elsewhere"},
                                "locations": [
                                    {
                                        "physicalLocation": {
                                            "artifactLocation": {
                                                "uri": "api/routers/wiki.py"
                                            },
                                            "region": {"startLine": 110},
                                        }
                                    }
                                ],
                            },
                        ],
                        rules=rules,
                    )
                ),
                encoding="utf-8",
            )
            javascript.write_text(json.dumps(sarif_payload([])), encoding="utf-8")

            summary = normalize_sarif(
                [python, javascript],
                repo="owner/repo",
                sha=SHA,
                ref="main",
                run={
                    "databaseId": 42,
                    "url": "https://example.invalid/run/42",
                    "createdAt": "2026-12-08T00:00:00Z",
                    "conclusion": "success",
                },
            )

        self.assertEqual(summary["totals"]["results"], 2)
        self.assertEqual(summary["totals"]["byLevel"], {"error": 2})
        self.assertEqual(summary["totals"]["byRule"], {"py/path-injection": 2})
        self.assertEqual(summary["run"]["id"], 42)
        self.assertEqual(summary["sha"], SHA)
        self.assertEqual(summary["results"][0]["path"], "api/routers/wiki.py")
        self.assertEqual(summary["results"][1]["startLine"], 34)
        self.assertEqual(summary["results"][1]["endLine"], 36)
        self.assertEqual(summary["results"][0]["level"], "error")
        self.assertEqual(summary["results"][0]["securitySeverity"], 7.5)
        self.assertEqual(summary["sarifFiles"], ["javascript.sarif", "python.sarif"])

    def test_empty_sarif_is_supported(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "python.sarif"
            path.write_text(json.dumps(sarif_payload([])), encoding="utf-8")
            summary = normalize_sarif(
                [path],
                repo="owner/repo",
                sha=SHA,
                ref="main",
                run={"databaseId": 1, "url": "u"},
            )

        self.assertEqual(summary["totals"]["results"], 0)
        self.assertEqual(summary["totals"]["byLevel"], {})
        self.assertEqual(summary["totals"]["byRule"], {})

    def test_format_summary_includes_totals_and_locations(self) -> None:
        summary = {
            "sha": SHA,
            "run": {"url": "https://example.invalid/run/42"},
            "totals": {
                "results": 1,
                "byLevel": {"error": 1},
                "byRule": {"py/path-injection": 1},
            },
            "results": [
                {
                    "path": "api/service.py",
                    "startLine": 10,
                    "ruleId": "py/path-injection",
                    "message": "Path injection",
                }
            ],
        }

        rendered = format_summary(summary)

        self.assertIn("Results: 1", rendered)
        self.assertIn("py/path-injection", rendered)
        self.assertIn("api/service.py:10", rendered)


class RunLookupTests(unittest.TestCase):
    def test_prefers_exact_run_name(self) -> None:
        runs = [
            {
                "databaseId": 1,
                "displayTitle": f"CodeQL commit {SHA}",
                "createdAt": "2026-12-08T00:00:00Z",
            },
            {
                "databaseId": 2,
                "displayTitle": "CodeQL commit scan",
                "createdAt": "2026-12-08T00:01:00Z",
            },
        ]

        self.assertEqual(find_run_for_sha(runs, SHA)["databaseId"], 1)

    def test_falls_back_to_recent_dispatch(self) -> None:
        now = datetime.now(UTC)
        runs = [
            {
                "databaseId": 3,
                "displayTitle": "CodeQL commit scan",
                "event": "workflow_dispatch",
                "createdAt": now.isoformat().replace("+00:00", "Z"),
            }
        ]

        self.assertEqual(
            find_run_for_sha(runs, SHA, dispatched_at=now.timestamp())["databaseId"],
            3,
        )


class CacheTests(unittest.TestCase):
    def test_cache_round_trip(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            target = cache_dir(root, SHA)
            target.mkdir(parents=True)
            summary = {"sha": SHA, "totals": {"results": 0}}
            (target / "summary.json").write_text(json.dumps(summary), encoding="utf-8")

            self.assertEqual(load_cached_summary(root, SHA), summary)
            self.assertIsNone(load_cached_summary(root, "f" * 40))


if __name__ == "__main__":
    unittest.main()
