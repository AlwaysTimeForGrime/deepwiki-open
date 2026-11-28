#!/usr/bin/env bash
set -euo pipefail
PYTHON="${AUTORESEARCH_PYTHON:-C:/Projects/deepwiki-open/api/.venv/Scripts/python.exe}"
"$PYTHON" .auto/holdout_measure.py
