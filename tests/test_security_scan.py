from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from security_scan import (
    gate_failed,
    normalize_betterleaks,
    normalize_grype,
    normalize_osv,
    normalize_syft,
    normalize_trivy,
)


class GrypeTests(unittest.TestCase):
    def test_counts_matches(self) -> None:
        result = normalize_grype(
            {
                "matches": [
                    {
                        "vulnerability": {"id": "CVE-1", "severity": "Critical"},
                        "artifact": {"name": "a", "version": "1"},
                    },
                    {
                        "vulnerability": {"id": "CVE-2", "severity": "High"},
                        "artifact": {"name": "b", "version": "2"},
                    },
                    {
                        "vulnerability": {"id": "CVE-3", "severity": "High"},
                        "artifact": {"name": "c", "version": "3"},
                    },
                ]
            }
        )

        self.assertEqual(result["counts"]["critical"], 1)
        self.assertEqual(result["counts"]["high"], 2)
        self.assertEqual(len(result["findings"]), 3)


class TrivyTests(unittest.TestCase):
    def test_counts_vulnerabilities_secrets_and_misconfigurations(self) -> None:
        result = normalize_trivy(
            {
                "Results": [
                    {
                        "Target": "package-lock.json",
                        "Vulnerabilities": [
                            {
                                "VulnerabilityID": "CVE-1",
                                "Severity": "HIGH",
                                "PkgName": "x",
                            }
                        ],
                        "Secrets": [{"RuleID": "aws-key", "Severity": "CRITICAL"}],
                        "Misconfigurations": [{"ID": "DS001", "Severity": "MEDIUM"}],
                    }
                ]
            }
        )

        self.assertEqual(result["counts"]["critical"], 1)
        self.assertEqual(result["counts"]["high"], 1)
        self.assertEqual(result["counts"]["medium"], 1)
        self.assertEqual(
            {finding["kind"] for finding in result["findings"]},
            {"vulnerability", "secret", "misconfiguration"},
        )


class OsvTests(unittest.TestCase):
    def test_uses_database_and_cvss_severity(self) -> None:
        result = normalize_osv(
            {
                "results": [
                    {
                        "packages": [
                            {
                                "package": {"name": "pkg", "version": "1.0"},
                                "vulnerabilities": [
                                    {
                                        "id": "GHSA-1",
                                        "database_specific": {"severity": "High"},
                                    },
                                    {
                                        "id": "GHSA-2",
                                        "severity": [
                                            {"type": "CVSS_V3", "score": "9.8"}
                                        ],
                                    },
                                ],
                            }
                        ]
                    }
                ]
            }
        )

        self.assertEqual(result["counts"]["high"], 1)
        self.assertEqual(result["counts"]["critical"], 1)
        self.assertEqual(len(result["findings"]), 2)


class BetterleaksTests(unittest.TestCase):
    def test_maps_confidence_to_severity(self) -> None:
        result = normalize_betterleaks(
            [
                {
                    "RuleID": "github-pat",
                    "Attributes": {"confidence": "high"},
                    "File": "a",
                    "StartLine": 1,
                },
                {
                    "RuleID": "generic",
                    "Attributes": {"confidence": "medium"},
                    "File": "b",
                    "StartLine": 2,
                },
            ]
        )

        self.assertEqual(result["counts"]["high"], 1)
        self.assertEqual(result["counts"]["medium"], 1)
        self.assertEqual(result["findings"][0]["file"], "a")


class SyftTests(unittest.TestCase):
    def test_counts_components(self) -> None:
        result = normalize_syft({"components": [{"name": "a"}, {"name": "b"}]})

        self.assertEqual(result["packages"], 2)


class GateTests(unittest.TestCase):
    def test_gate_uses_threshold(self) -> None:
        tools = {
            "grype": {
                "counts": {
                    "critical": 0,
                    "high": 1,
                    "medium": 0,
                    "low": 0,
                    "unknown": 0,
                }
            },
        }

        self.assertTrue(gate_failed(tools, "high"))
        self.assertFalse(gate_failed(tools, "critical"))
        self.assertFalse(gate_failed(tools, "none"))

    def test_unknown_does_not_fail_gate(self) -> None:
        tools = {"grype": {"counts": {"unknown": 3}}}

        self.assertFalse(gate_failed(tools, "low"))


if __name__ == "__main__":
    unittest.main()
