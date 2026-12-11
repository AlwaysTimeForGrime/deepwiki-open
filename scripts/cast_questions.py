#!/usr/bin/env python
"""Generate retrieval queries from a Python corpus.

Emits the bench's legacy query record format:
``{"query", "file", "doc_start", "start", "end"}``.

Questions come from function docstrings, de-leaked by dropping any question that
mentions the symbol name — otherwise the embedding could match on the name and
measure string lookup instead of retrieval.

    python scripts/cast_questions.py api --out api-questions.json --count 100
"""

from __future__ import annotations

import argparse
import ast
import json
from pathlib import Path


def _first_sentence(text: str) -> str:
    line = next((part.strip() for part in text.splitlines() if part.strip()), "")
    for stop in (". ", "? ", "! "):
        index = line.find(stop)
        if 0 <= index:
            return line[: index + 1].strip()
    return line.strip()


def _walk(root: Path) -> list[Path]:
    skip = {"__pycache__", "node_modules", ".git", "_build", ".venv"}
    files: list[Path] = []
    for path in sorted(root.rglob("*.py")):
        if any(part in skip for part in path.parts):
            continue
        files.append(path)
    return files


def build(root: Path, count: int) -> list[dict]:
    records: list[dict] = []
    for path in _walk(root):
        try:
            tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
        except SyntaxError:
            continue
        rel = path.relative_to(root).as_posix()
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            doc = ast.get_docstring(node) or ""
            question = _first_sentence(doc)
            if len(question) < 20:
                continue
            if node.name.lower() in question.lower():
                continue
            end = getattr(node, "end_lineno", None) or node.lineno
            records.append(
                {
                    "query": question,
                    "file": rel,
                    "doc_start": node.body[0].lineno if node.body else node.lineno,
                    "start": node.lineno,
                    "end": end,
                }
            )
            if len(records) >= count:
                return records
    return records


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path, help="Corpus root.")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--count", type=int, default=100)
    args = parser.parse_args()

    root = args.path.resolve()
    records = build(root, args.count)
    args.out.write_text(json.dumps(records, indent=1), encoding="utf-8")
    print(f"{len(records)} queries from {root} -> {args.out}")
    return 0 if records else 1


if __name__ == "__main__":
    raise SystemExit(main())
