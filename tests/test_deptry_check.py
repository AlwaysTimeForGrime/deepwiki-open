from __future__ import annotations

import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from deptry_check import PROJECTS, build_commands, main


class DeptryCommandTests(unittest.TestCase):
    def test_covers_api_and_bench(self) -> None:
        commands = build_commands()

        self.assertEqual(len(commands), 2)
        self.assertIn("api", commands[0])
        self.assertIn("api/pyproject.toml", commands[0])
        self.assertIn("bench", commands[1])
        self.assertIn("bench/pyproject.toml", commands[1])

    def test_project_configs_exist(self) -> None:
        root = Path(__file__).resolve().parents[1]
        for _, config in PROJECTS:
            self.assertTrue((root / config).is_file(), config)


class DeptryMainTests(unittest.TestCase):
    def test_missing_tool_returns_two(self) -> None:
        with patch("deptry_check.shutil.which", return_value=None):
            self.assertEqual(main(), 2)

    def test_stops_on_first_failure(self) -> None:
        first = subprocess.CompletedProcess(args=[], returncode=1)
        with (
            patch("deptry_check.shutil.which", return_value="deptry"),
            patch("deptry_check.subprocess.run", return_value=first) as run,
        ):
            self.assertEqual(main(), 1)
        self.assertEqual(run.call_count, 1)


if __name__ == "__main__":
    unittest.main()
