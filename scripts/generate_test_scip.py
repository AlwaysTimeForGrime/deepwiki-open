"""Generate a SCIP index for a test source tree without type diagnostics.

From the repository root, run:
    uv run --project bench --locked --group dev python scripts/generate_test_scip.py ROOT OUTPUT.scip
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("root", type=Path, help="fixture source directory")
    parser.add_argument("output", type=Path, help="destination for the SCIP index")
    args = parser.parse_args()

    root = args.root.resolve()
    output = args.output.absolute()
    if not root.is_dir():
        parser.error(f"source directory does not exist: {root}")
    pyrefly = shutil.which("pyrefly")
    if pyrefly is None:
        parser.error("pyrefly is unavailable; run with uv --project bench --group dev")

    try:
        output.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="test-scip-", dir=output.parent) as temp:
            index = Path(temp) / "index.scip"
            # Point config discovery at the null device. All indexing settings are flags.
            result = subprocess.run(
                [
                    pyrefly,
                    "check",
                    "--config", os.devnull,
                    "--preset", "off",
                    "--summary=none",
                    "--search-path", str(root),
                    "--disable-search-path-heuristics",
                    "--enable-fallback-search-path=false",
                    "--skip-interpreter-query",
                    "--use-ignore-files=false",
                    "--check-unannotated-defs=true",
                    "--infer-return-types", "checked",
                    "--report-scip", str(index),
                    "**/*.py", "**/*.pyi",
                ],
                cwd=root,
                check=False,
            )
            if result.returncode:
                return result.returncode
            if not index.is_file() or index.stat().st_size == 0:
                print("Pyrefly did not produce a SCIP index.", file=sys.stderr)
                return 1
            index.replace(output)
    except OSError as exc:
        print(f"Could not generate SCIP: {exc}", file=sys.stderr)
        return 1
    print(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
