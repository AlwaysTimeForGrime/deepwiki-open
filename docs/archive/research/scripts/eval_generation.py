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
import os
import re
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
for entry in (ROOT, ROOT / "bench", ROOT / "scripts"):
    if str(entry) not in sys.path:
        sys.path.insert(0, str(entry))

import tiktoken
import tree_sitter as ts
import tree_sitter_rust as tsr
from dotenv import load_dotenv

load_dotenv(ROOT / ".env")
load_dotenv()

from eval_retrieval import (  # noqa: E402
    embed_groups_cached,
    group_corpus,
    naive_chunks,
    normalise,
    rust_files,
    structural_chunks,
)
from deepwiki_bench.evaluators.generation import (  # noqa: E402
    GenerationEvaluator,
    cited_symbol_coverage,
    extract_citations,
)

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


def module_files(module: Path) -> list[Path]:
    """A Rust module's files: its package directory plus the sibling .rs file."""
    files = set(module.glob("*.rs"))
    parent = module.parent / f"{module.name}.rs"
    if parent.is_file():
        files.add(parent)
    return sorted(files)


def module_symbols(directory: Path) -> list[dict]:
    """Top-level Rust items in the module's files."""
    symbols: list[dict] = []
    for file in module_files(directory):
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
        pattern = re.compile(rf"(?<![A-Za-z0-9_]){re.escape(symbol['name'])}(?![A-Za-z0-9_])")
        in_context = bool(pattern.search(context))
        in_page = bool(pattern.search(page))
        symbol_result = cited_symbol_coverage(page, context, [symbol])
        status = (
            "covered"
            if symbol_result["covered"]
            else "bad_synthesis"
            if symbol_result["context_only"]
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
        f"- {file.relative_to(repo).as_posix()}" for file in module_files(module)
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
) -> tuple[list[dict], bool]:
    """Rerank the candidate order, falling back to cosine order.

    Returns the kept chunks and whether the reranker actually reordered them.
    """
    documents = [chunks[index] for index in order]
    if reranker is None:
        return documents[:keep], False
    wrapped = [SimpleNamespace(text=document["text"]) for document in documents]
    try:
        positions = reranker.reorder(query, wrapped)
        used = bool(getattr(reranker, "last_call_ok", True))
    except Exception:
        positions = list(range(len(documents)))
        used = False
    if not used:
        return documents[:keep], False
    return [documents[position] for position in positions[:keep]], True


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


DEFAULT_VOYAGE_MODEL = "voyage-context-4"


def model_cache_suffix(model: str) -> str:
    """Separate cache entries for non-default embedding models."""
    if model == DEFAULT_VOYAGE_MODEL:
        return ""
    slug = re.sub(r"[^A-Za-z0-9]+", "-", model).strip("-")
    return f"-{slug}" if slug else ""


def build_diagnostic_corpus(
    repo: Path, stride: int, chunk_budget: int, focus: list[Path] | None = None
) -> list[dict]:
    """Structured chunks for the repo, with repo-relative paths.

    ``focus`` modules are always indexed, even when the stride sample omits
    them; without that, a page can be asked to retrieve code that is not in
    the corpus at all.
    """
    files = set(rust_files(repo, stride))
    for module in focus or []:
        files.update(module_files(module))
    corpus: list[dict] = []
    for file in sorted(files):
        text = file.read_text(encoding="utf8", errors="replace")
        for chunk in structural_chunks(text, file, chunk_budget):
            chunk["file"] = file.relative_to(repo).as_posix()
            corpus.append(chunk)
    return corpus


def corpus_vectors(
    corpus: list[dict],
    model: str,
    dimensions: int,
    tpm: int,
    chunk_budget: int,
) -> np.ndarray:
    """Load or compute the contextual document vectors for a corpus."""
    groups = group_corpus(corpus)
    key = (
        f"corpus-structured-{chunk_budget}-{chunk_budget}"
        f"{model_cache_suffix(model)}"
    )
    cache_dir = ROOT / "scripts" / ".cache"
    pattern = f"{key}-context-d{dimensions}-*.pkl"
    before = set(cache_dir.glob(pattern))
    grouped = embed_groups_cached(
        key,
        [[corpus[index]["text"] for index in group] for group in groups],
        model,
        "document",
        tpm,
        dimensions,
    )
    after = set(cache_dir.glob(pattern))
    if before and not (after - before):
        print(f"loaded {len(corpus)} chunks (cache hit)")
    else:
        print(f"embedded {len(corpus)} chunks (cache miss)")

    vectors = np.zeros((len(corpus), dimensions), dtype=np.float32)
    for group_vectors, indices in zip(grouped, groups):
        for vector, index in zip(group_vectors, indices):
            vectors[index] = vector
    return normalise(vectors)


def query_vector(text: str, model: str, dimensions: int, tpm: int) -> np.ndarray:
    """Embed one retrieval query with the contextual endpoint's query role."""
    key = f"diagnostic-queries{model_cache_suffix(model)}"
    grouped = embed_groups_cached(
        key, [[text]], model, "query", tpm, dimensions
    )
    vector = np.asarray([grouped[0][0]], dtype=np.float32)
    return normalise(vector)[0]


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
    citations = extract_citations(text)
    context = {}
    for citation in citations:
        path = repo / citation["file"]
        if path.is_file():
            context[citation["file"]] = {"line_count": len(path.read_text(encoding="utf8", errors="replace").splitlines())}
    result = GenerationEvaluator().evaluate(
        text,
        expected_symbols=(),
        expected_citations=citations,
        cached_context=context,
    )
    total = len(citations)
    invalid = int(result.metrics["unsupported_citations"])
    return total - invalid, total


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
    parser.add_argument("--out", type=Path, default=None)
    parser.add_argument(
        "--retrieval",
        action="store_true",
        help="build context from retrieved chunks instead of module files",
    )
    parser.add_argument("--stride", type=int, default=20)
    parser.add_argument("--chunk-budget", type=int, default=1400)
    parser.add_argument("--voyage-model", default="voyage-context-4")
    parser.add_argument("--voyage-dimensions", type=int, default=1024)
    parser.add_argument(
        "--tpm", type=int, default=int(os.environ.get("EMBED_TPM", "600000"))
    )
    args = parser.parse_args()
    if args.out is None:
        name = "diagnostic.json" if args.retrieval else "generation.json"
        args.out = ROOT / "scripts" / ".cache" / name

    from openai import OpenAI

    client = OpenAI()
    modules = pick_modules(args.path, args.modules, args.min_impl_ratio)
    if not modules:
        print("no suitable modules found")
        return 1

    corpus: list[dict] = []
    vectors = None
    reranker = None
    if args.retrieval:
        corpus = build_diagnostic_corpus(
            args.path, args.stride, args.chunk_budget, focus=modules
        )
        vectors = corpus_vectors(
            corpus,
            args.voyage_model,
            args.voyage_dimensions,
            args.tpm,
            args.chunk_budget,
        )
        if os.environ.get("VOYAGE_API_KEY"):
            from api.rag.reranker import VoyageReranker

            reranker = VoyageReranker(
                model="rerank-3-lite", candidates=20, top_n=8
            )
        print(f"reranker: {'on' if reranker else 'off'}")

    results = []
    for module in modules:
        print(f"\n=== {module.relative_to(args.path)} ===")
        if args.retrieval:
            symbols = module_symbols(module)
            query = module_query(args.path, module)
            qvec = query_vector(
                query, args.voyage_model, args.voyage_dimensions, args.tpm
            )
            order = rank_chunks(corpus, vectors, qvec, candidates=20)
            kept, reranked = apply_rerank(
                query, corpus, order, reranker, keep=8
            )
            context, used = assemble_context(kept, args.budget)
            page = generate(client, module, context)
            coverage = symbol_coverage(symbols, context, page)
            valid, total = groundedness(args.path, page)
            covered = sum(1 for row in coverage if row["status"] == "covered")
            print(
                f"  retrieval  context {used} tok"
                f" | symbols {covered}/{len(coverage)}"
                f" | citations {valid}/{total}"
                f" | rerank {'on' if reranked else 'off'}"
                f" | {len(page.split())} words"
            )
            results.append(
                {
                    "module": str(module.relative_to(args.path)),
                    "context": context,
                    "page": page,
                    "symbols": coverage,
                    "groundedness": [valid, total],
                    "rerank": reranked,
                }
            )
            continue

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

    if args.retrieval:
        print(f"wrote {args.out}")
        return 0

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
