#!/usr/bin/env python
"""Does structural chunking produce better generated documentation?

For a few modules, assemble context under both chunkers at the same token
budget, ask gpt-5.4-mini to write an architecture section from it, then judge
the two blind and order-swapped. Also checks groundedness: every `file.rs:line`
citation must point at a real file and a real line range.

    uv run --project api python scripts/eval_generation.py <repo> --modules 5

This is a spot-check, not a benchmark. Five modules cannot settle a product
decision; they can catch a regression and show whether the effect is worth a
larger study.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
for entry in (ROOT, ROOT / "scripts"):
    if str(entry) not in sys.path:
        sys.path.insert(0, str(entry))

import tiktoken
import tree_sitter as ts
import tree_sitter_rust as tsr
from dotenv import load_dotenv

load_dotenv(ROOT / ".env")
load_dotenv()

from eval_retrieval import naive_chunks, structural_chunks  # noqa: E402

ENC = tiktoken.get_encoding("cl100k_base")
PARSER = ts.Parser(language=ts.Language(tsr.language()))
ITEM_TYPES = {"impl_item", "function_item", "struct_item", "enum_item", "trait_item"}
CITATION_RE = re.compile(r"([A-Za-z0-9_./\\-]+\.rs):(\d+)(?:-(\d+))?")
MODEL = "gpt-5.4-mini"

SYSTEM = (
    "You write precise architecture documentation for a Rust codebase. You use "
    "only the code provided. Every claim must cite a file and line range in the "
    "form path/to/file.rs:start-end."
)

JUDGE_SYSTEM = (
    "You compare two documentation excerpts about the same Rust module. Judge "
    "which is more complete, accurate and coherent. You do not reward length. "
    'Reply with JSON: {"better": "A"|"B"|"tie", "why": "one sentence"}.'
)


def impl_share(directory: Path) -> float:
    """Fraction of top-level item nodes that are impl blocks.

    Large impl blocks are what recursion splits across chunks, so modules with a
    high share are the interesting case for generation quality.
    """
    impls = items = 0
    for file in list(directory.glob("*.rs"))[:4]:
        try:
            root = PARSER.parse(file.read_bytes()).root_node
        except OSError:
            continue
        stack = [root]
        while stack:
            node = stack.pop()
            if node.type in ITEM_TYPES:
                items += 1
                if node.type == "impl_item":
                    impls += 1
            stack.extend(node.children)
    return impls / items if items else 0.0


SYMBOL_TYPES = {
    "function_item",
    "struct_item",
    "enum_item",
    "trait_item",
    "type_item",
    "const_item",
    "static_item",
    "union_item",
    "macro_definition",
}


def module_symbols(directory: Path) -> list[dict]:
    """Top-level Rust items in the module's direct files."""
    symbols: list[dict] = []
    for file in sorted(directory.glob("*.rs")):
        try:
            root = PARSER.parse(file.read_bytes()).root_node
        except OSError:
            continue
        for node in root.named_children:
            if node.type not in SYMBOL_TYPES and node.type != "impl_item":
                continue
            field = "type" if node.type == "impl_item" else "name"
            name = node.child_by_field_name(field)
            if name is None:
                continue
            symbols.append(
                {
                    "name": name.text.decode("utf8", errors="replace"),
                    "file": file.name,
                    "start": node.start_point.row + 1,
                    "end": node.end_point.row + 1,
                }
            )
    return symbols


def symbol_coverage(symbols: list[dict], context: str, page: str) -> list[dict]:
    """Where each symbol appears: both, context only, or neither."""
    rows: list[dict] = []
    for symbol in symbols:
        pattern = re.compile(
            rf"(?<![A-Za-z0-9_]){re.escape(symbol['name'])}(?![A-Za-z0-9_])"
        )
        in_context = bool(pattern.search(context))
        in_page = bool(pattern.search(page))
        status = (
            "covered"
            if in_context and in_page
            else "bad_synthesis"
            if in_context
            else "missing_context"
        )
        rows.append(
            {**symbol, "in_context": in_context, "in_page": in_page, "status": status}
        )
    return rows


def module_query(repo: Path, module: Path) -> str:
    """Approximate the production page prompt with a module and its files."""
    relative = module.relative_to(repo).as_posix()
    lines = [f"Module: {relative}"]
    lines.extend(
        f"- {file.relative_to(repo).as_posix()}" for file in sorted(module.glob("*.rs"))
    )
    return "\n".join(lines)


def rank_chunks(
    corpus: list[dict], vectors, query_vector, candidates: int = 20
) -> list[int]:
    """Indices of the most cosine-similar chunks, best first."""
    matrix = np.asarray(vectors, dtype=np.float32)
    norms = np.linalg.norm(matrix, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    matrix = matrix / norms
    query = np.asarray(query_vector, dtype=np.float32)
    query = query / max(float(np.linalg.norm(query)), 1e-12)
    scores = matrix @ query
    return [int(index) for index in np.argsort(-scores)[:candidates]]


def apply_rerank(
    query: str, chunks: list[dict], order: list[int], reranker, keep: int = 8
) -> list[dict]:
    """Rerank the candidate order, falling back to cosine order."""
    documents = [chunks[index] for index in order]
    if reranker is None:
        return documents[:keep]
    wrapped = [SimpleNamespace(text=document["text"]) for document in documents]
    positions = reranker.reorder(query, wrapped)
    return [documents[position] for position in positions[:keep]]


def assemble_context(chunks: list[dict], budget: int) -> tuple[str, int]:
    """Format ordered chunks until the token budget is exhausted."""
    parts: list[str] = []
    used = 0
    for chunk in chunks:
        body = (
            f"## {chunk['file']}:{chunk['start']}-{chunk['end']}\n"
            f"{chunk['text']}\n"
        )
        cost = len(ENC.encode(body))
        if used + cost > budget:
            break
        parts.append(body)
        used += cost
    return "\n".join(parts), used


def pick_modules(repo: Path, count: int, min_impl: float = 0.0) -> list[Path]:
    """Directories with enough Rust to document, deterministic selection."""
    candidates: list[Path] = []
    for directory in sorted({p.parent for p in repo.rglob("*.rs") if "target" not in p.parts}):
        files = list(directory.glob("*.rs"))
        lines = 0
        for file in files:
            try:
                lines += len(file.read_text(encoding="utf8", errors="replace").splitlines())
            except OSError:
                continue
        if 4 <= len(files) <= 12 and 400 <= lines <= 2500:
            if min_impl and impl_share(directory) < min_impl:
                continue
            candidates.append(directory)
    if not candidates:
        return []
    stride = max(1, len(candidates) // count)
    return candidates[::stride][:count]


def build_context(repo: Path, module: Path, variant: str, budget: int) -> tuple[str, int]:
    parts: list[str] = []
    used = 0
    for file in sorted(module.glob("*.rs")):
        text = file.read_text(encoding="utf8", errors="replace")
        relative = str(file.relative_to(repo)).replace("\\", "/")
        chunks = (
            naive_chunks(text)
            if variant == "naive"
            else structural_chunks(text, file, 1400)
        )
        for chunk in chunks:
            body = (
                f"## {relative}:{chunk['start']}-{chunk['end']}\n{chunk['text']}\n"
            )
            cost = len(ENC.encode(body))
            if used + cost > budget:
                return "\n".join(parts), used
            parts.append(body)
            used += cost
    return "\n".join(parts), used


def generate(client, module: Path, context: str) -> str:
    response = client.chat.completions.create(
        model=MODEL,
        messages=[
            {"role": "system", "content": SYSTEM},
            {
                "role": "user",
                "content": (
                    f"Module: {module.name}\n\n"
                    "Write 150-250 words explaining what this module does, its "
                    "main types and how they interact. Cite file:line ranges.\n\n"
                    f"{context}"
                ),
            },
        ],
    )
    return (response.choices[0].message.content or "").strip()


def judge(client, module: Path, left: str, right: str) -> dict:
    response = client.chat.completions.create(
        model=MODEL,
        messages=[
            {"role": "system", "content": JUDGE_SYSTEM},
            {
                "role": "user",
                "content": (
                    f"Module: {module.name}\n\n=== A ===\n{left}\n\n=== B ===\n{right}"
                ),
            },
        ],
        response_format={"type": "json_object"},
    )
    try:
        return json.loads(response.choices[0].message.content or "{}")
    except json.JSONDecodeError:
        return {"better": "tie", "why": "unparseable judgement"}


def groundedness(repo: Path, text: str) -> tuple[int, int]:
    """How many citations point at a real file and a real line range."""
    total = valid = 0
    for match in CITATION_RE.finditer(text):
        total += 1
        path = repo / match.group(1).replace("\\", "/")
        start = int(match.group(2))
        end = int(match.group(3) or start)
        if not path.is_file():
            continue
        lines = len(path.read_text(encoding="utf8", errors="replace").splitlines())
        if 1 <= start <= end <= lines:
            valid += 1
    return valid, total


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    parser.add_argument("--modules", type=int, default=5)
    parser.add_argument(
        "--min-impl-ratio",
        type=float,
        default=0.0,
        help="only modules where at least this share of items are impl blocks",
    )
    parser.add_argument("--budget", type=int, default=6000)
    parser.add_argument("--out", type=Path, default=ROOT / "scripts" / ".cache" / "generation.json")
    args = parser.parse_args()

    from openai import OpenAI

    client = OpenAI()
    modules = pick_modules(args.path, args.modules, args.min_impl_ratio)
    if not modules:
        print("no suitable modules found")
        return 1

    results = []
    for module in modules:
        print(f"\n=== {module.relative_to(args.path)} ===")
        texts = {}
        for variant in ("naive", "structured"):
            context, used = build_context(args.path, module, variant, args.budget)
            texts[variant] = generate(client, module, context)
            valid, total = groundedness(args.path, texts[variant])
            print(
                f"  {variant:<10} context {used} tok"
                f" | citations {valid}/{total}"
                f" | {len(texts[variant].split())} words"
            )

        first = judge(client, module, texts["naive"], texts["structured"])
        second = judge(client, module, texts["structured"], texts["naive"])
        # First call: A=naive, B=structured. Second call: A=structured, B=naive.
        first_vote = {"A": "naive", "B": "structured"}.get(first.get("better", ""), "tie")
        second_vote = {"A": "structured", "B": "naive"}.get(second.get("better", ""), "tie")
        verdict = first_vote if first_vote == second_vote else "tie"
        print(f"  judge: {first_vote} / {second_vote} (swapped) -> {verdict}")
        results.append(
            {
                "module": str(module.relative_to(args.path)),
                "texts": texts,
                "groundedness": {
                    variant: groundedness(args.path, texts[variant])
                    for variant in texts
                },
                "judge": {"first": first, "second": second, "verdict": verdict},
            }
        )

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(results, indent=2), encoding="utf8")

    wins = {"naive": 0, "structured": 0, "tie": 0}
    for result in results:
        wins[result["judge"]["verdict"]] += 1
    print(
        f"\npreference: structured {wins['structured']}"
        f" | naive {wins['naive']} | tie {wins['tie']}"
    )
    print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
