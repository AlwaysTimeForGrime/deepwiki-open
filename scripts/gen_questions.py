#!/usr/bin/env python
"""Generate non-leaky retrieval questions from a Rust repository.

The doc-comment query set is solvable by keyword search, because the doc
comment reuses the identifiers in the code. This script asks a chat model for a
plain-language question about a function, then rejects any question that reuses
an identifier from that function. The result is a query set where lexical
matching should fail and semantics have to do the work.

    uv run --project api python scripts/gen_questions.py <repo> --count 100

Writes JSON suitable for `eval_retrieval.py --questions`.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

from dotenv import load_dotenv

load_dotenv(ROOT / ".env")
load_dotenv()

from eval_retrieval import PARSER, TOKEN_RE, end_line, rust_files  # noqa: E402

SYSTEM = (
    "You write realistic questions that software developers ask when exploring "
    "an unfamiliar codebase. You describe intent in plain language. You never "
    "reuse identifiers, type names, function names, API names, or phrasing from "
    "the code or its comments."
)


def functions(path: Path, text: str, min_lines: int = 10, max_lines: int = 120):
    root = PARSER.parse(text.encode("utf8")).root_node
    stack = [root]
    while stack:
        node = stack.pop()
        span = node.end_point.row - node.start_point.row
        if node.type == "function_item" and min_lines <= span <= max_lines:
            name_node = node.child_by_field_name("name")
            name = name_node.text.decode("utf8") if name_node and name_node.text else ""
            yield {
                "name": name,
                "code": node.text.decode("utf8", "replace"),
                "file": str(path),
                "start": node.start_point.row + 1,
                "end": end_line(node),
            }
        stack.extend(node.children)


IDENTIFIER_TYPES = {
    "identifier",
    "field_identifier",
    "type_identifier",
    "scoped_identifier",
    "shorthand_field_identifier",
}


def code_identifiers(code: str) -> set[str]:
    """Real identifiers from the AST, ignoring words inside comments and strings."""
    root = PARSER.parse(code.encode("utf8")).root_node
    found: set[str] = set()
    stack = [root]
    while stack:
        node = stack.pop()
        if node.type in IDENTIFIER_TYPES and node.text:
            text = node.text.decode("utf8", "replace").lower()
            for part in text.split("::"):
                if len(part) > 3:
                    found.add(part)
        stack.extend(node.children)
    return found


def leaks(question: str, identifiers: set[str]) -> list[str]:
    """Identifiers from the code that survived into the question."""
    words = set(TOKEN_RE.findall(question.lower()))
    return sorted(identifiers & words)


def ask(client, code: str) -> str:
    response = client.chat.completions.create(
        model="gpt-5.4-mini",
        messages=[
            {"role": "system", "content": SYSTEM},
            {
                "role": "user",
                "content": (
                    "Write one question, under 25 words, that this code answers. "
                    "Do not name the function, its types, or any identifier.\n\n"
                    f"```rust\n{code}\n```"
                ),
            },
        ],
        max_completion_tokens=80,
    )
    return (response.choices[0].message.content or "").strip()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    parser.add_argument("--count", type=int, default=100)
    parser.add_argument("--stride", type=int, default=20)
    parser.add_argument("--out", type=Path, default=ROOT / "scripts" / ".cache" / "questions.json")
    args = parser.parse_args()

    from openai import OpenAI

    client = OpenAI()

    files = rust_files(args.path, args.stride)
    accepted: list[dict] = []
    rejected = attempts = 0

    for file in files:
        text = file.read_text(encoding="utf8", errors="replace")
        for function in functions(file, text):
            if len(accepted) >= args.count:
                break
            attempts += 1
            identifiers = code_identifiers(function["code"])
            question = ""
            for _ in range(2):
                try:
                    question = ask(client, function["code"])
                except Exception as exc:
                    print(f"  request failed: {type(exc).__name__}: {exc}")
                    question = ""
                    break
                if question and not leaks(question, identifiers):
                    break
                question = ""
            if not question:
                rejected += 1
                continue
            accepted.append(
                {
                    "query": question,
                    "file": function["file"],
                    "start": function["start"],
                    "end": function["end"],
                    "doc_start": function["start"],
                }
            )
            print(f"[{len(accepted)}/{args.count}] {question[:90]}")
        if len(accepted) >= args.count:
            break

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(accepted, indent=2), encoding="utf8")
    print(
        f"\naccepted {len(accepted)}/{attempts} attempts "
        f"(rejected {rejected} for identifier leakage); wrote {args.out}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
