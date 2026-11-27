#!/usr/bin/env bash
set -euo pipefail
ROOT="$(git rev-parse --show-toplevel)"
PYTHON="${AUTORESEARCH_PYTHON:-C:/Projects/deepwiki-open/api/.venv/Scripts/python.exe}"
export PYTHONPATH="$ROOT/bench:$ROOT${PYTHONPATH:+:$PYTHONPATH}"
"$PYTHON" -m pytest "$ROOT/bench/tests" -q
"$PYTHON" "$ROOT/scripts/check_agents_md_size.py" --repo "$ROOT"
"$PYTHON" "$ROOT/scripts/check_generated_docs.py" --strict --repo "$ROOT"
git -C "$ROOT" diff --check
