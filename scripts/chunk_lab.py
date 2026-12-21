#!/usr/bin/env python
"""chunk_lab - offline chunking preview.

Compare chunkers over a Rust file without running the API, the frontend, an
embedder or an LLM.

    uv run --project api python scripts/chunk_lab.py <file-or-dir> [options]

Variants:
    naive    the configured word splitter (api/config/embedder.json)
    current  api.rag.structural_splitter.TreeSitterStructuralSplitter, as wired
    cast     the cAST algorithm from arXiv:2506.15655: no node allowlist,
             recurse when a node exceeds the budget, merge sibling windows,
             slice the original source span

The audit is the interesting part: it counts doc comments and attributes from
the parse tree that survive into the chunks, plus how much of the file's
non-whitespace content the chunks cover.
"""

from __future__ import annotations

from tree_sitter import Node
import argparse
import sys
from itertools import accumulate
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import tiktoken
import tree_sitter as ts
import tree_sitter_rust as tsr

ENC = tiktoken.get_encoding("cl100k_base")
PARSER = ts.Parser(language=ts.Language(tsr.language()))

COMMENT_NODE_TYPES = {"line_comment", "block_comment"}
ATTR_NODE_TYPES = {"attribute_item"}


def nws(text: str) -> int:
    return sum(1 for ch in text if not ch.isspace())


def tokens(text: str) -> int:
    return len(ENC.encode(text))


def squash(text: str) -> str:
    return "".join(text.split())


# --------------------------------------------------------------------------
# variants
# --------------------------------------------------------------------------


def naive_chunks(text: str) -> list[dict]:
    from adalflow.core.types import Document

    from api.config import configs
    from api.rag.pipeline import LineTrackingTextSplitter

    splitter = LineTrackingTextSplitter(**configs["text_splitter"])
    docs = splitter.call([Document(text=text, meta_data={})])
    return [
        {
            "text": d.text,
            "start": d.meta_data.get("start_line"),
            "end": d.meta_data.get("end_line"),
        }
        for d in docs
    ]


def current_chunks(text: str) -> list[dict]:
    from adalflow.core.types import Document

    from api.config import configs
    from api.rag.pipeline import LineTrackingTextSplitter
    from api.rag.structural_splitter import TreeSitterStructuralSplitter

    splitter = TreeSitterStructuralSplitter(
        language="rust",
        max_chunk_size=2000,
        chunk_expansion=False,
        fallback_splitter=LineTrackingTextSplitter(**configs["text_splitter"]),
    )
    docs = splitter.call([Document(text=text, meta_data={"file_path": "sample.rs"})])
    return [
        {
            "text": d.text,
            "start": (d.meta_data or {}).get("start_line"),
            "end": (d.meta_data or {}).get("end_line"),
        }
        for d in docs
    ]


def cast_chunks(src: bytes, budget: int) -> list[dict]:
    tree = PARSER.parse(src)
    root = tree.root_node

    prefix = [0] + list(accumulate(1 if not chr(b).isspace() else 0 for b in src))

    def size(node: Node) -> int:
        return prefix[node.end_byte] - prefix[node.start_byte]

    def merge(windows: list[list]) -> list[list]:
        merged: list[list] = []
        for window in windows:
            if merged:
                combined = merged[-1] + window
                if sum(size(n) for n in combined) <= budget:
                    merged[-1] = combined
                    continue
            merged.append(list(window))
        return merged

    def split(nodes: list[Node]) -> list[list]:
        out: list[list] = []
        cur: list = []
        cur_size = 0

        def flush() -> None:
            nonlocal cur, cur_size
            if cur:
                out.append(cur)
                cur, cur_size = [], 0

        for node in nodes:
            node_size = size(node)
            if node_size > budget:
                flush()
                if node.child_count:
                    out.extend(merge(split(node.children)))
                else:
                    out.append([node])  # indivisible leaf: keep it whole
                continue
            if cur and cur_size + node_size > budget:
                flush()
            cur.append(node)
            cur_size += node_size
        flush()
        return out

    if size(root) <= budget:
        windows = [[root]]
    else:
        windows = split(root.children)

    chunks = []
    for window in windows:
        first, last = window[0], window[-1]
        chunks.append(
            {
                "text": src[first.start_byte : last.end_byte].decode("utf8", "replace"),
                "start": first.start_point.row + 1,
                "end": last.end_point.row + 1,
            }
        )
    return chunks


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------


def locate_lines(chunks: list[dict], text: str) -> None:
    """Best-effort line numbers for chunkers that do not report them."""
    lines = text.splitlines()
    cursor = 0
    for chunk in chunks:
        body = [
            ln
            for ln in chunk["text"].splitlines()
            if not ln.startswith("// File:") and not ln.startswith("// Title:")
        ]
        while body and not body[0].strip():
            body.pop(0)
        while body and not body[-1].strip():
            body.pop()
        if not body:
            continue
        try:
            start = lines.index(body[0], cursor)
        except ValueError:
            continue
        end = start
        for offset in range(start, len(lines)):
            if lines[offset] == body[-1]:
                end = offset
                break
        chunk["start"] = start + 1
        chunk["end"] = end + 1
        cursor = start


def audit(src: bytes, chunks: list[dict]) -> dict:
    text = src.decode("utf8", "replace")
    joined = squash("".join(c["text"] for c in chunks))
    source_nws = max(nws(text), 1)

    kept_comments = total_comments = 0
    kept_attrs = total_attrs = 0

    stack = [PARSER.parse(src).root_node]
    while stack:
        node = stack.pop()
        if node.type in COMMENT_NODE_TYPES:
            total_comments += 1
            if squash(node.text.decode("utf8", "replace")) in joined:
                kept_comments += 1
        elif node.type in ATTR_NODE_TYPES:
            total_attrs += 1
            if squash(node.text.decode("utf8", "replace")) in joined:
                kept_attrs += 1
        stack.extend(node.children)

    return {
        "coverage": sum(nws(c["text"]) for c in chunks) / source_nws,
        "comments": (kept_comments, total_comments),
        "attrs": (kept_attrs, total_attrs),
    }


def pct(values: list[int], q: float) -> int:
    if not values:
        return 0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, int(round(q * (len(ordered) - 1))))
    return ordered[idx]


def summarize(src: bytes, chunks: list[dict]) -> dict:
    """One-line-per-file statistics, used by --summary."""
    sizes = [nws(c["text"]) for c in chunks]
    toks = [tokens(c["text"]) for c in chunks]
    result = audit(src, chunks)
    return {
        "n": len(chunks),
        "tok_mean": sum(toks) // max(len(toks), 1),
        "tok_p95": pct(toks, 0.95),
        "coverage": result["coverage"],
        "comments": result["comments"],
        "attrs": result["attrs"],
    }


def report(name: str, src: bytes, chunks: list[dict], show: bool) -> None:
    sizes = [nws(c["text"]) for c in chunks]
    toks = [tokens(c["text"]) for c in chunks]
    result = audit(src, chunks)

    print(f"\n{name}: {len(chunks)} chunks")
    print(f"  {'#':>3}  {'lines':>11}  {'nws':>5}  {'tok':>5}  first line")
    for i, chunk in enumerate(chunks):
        if not show and i >= 20:
            print(f"  ... {len(chunks) - 20} more (use --show)")
            break
        span = (
            f"{chunk['start']}-{chunk['end']}"
            if chunk["start"] is not None
            else "?"
        )
        first = next((ln.strip() for ln in chunk["text"].splitlines() if ln.strip()), "")
        print(f"  {i:>3}  {span:>11}  {sizes[i]:>5}  {toks[i]:>5}  {first[:60]}")

    kept_c, total_c = result["comments"]
    kept_a, total_a = result["attrs"]
    print(
        f"  nws mean {sum(sizes) // max(len(sizes), 1)} p95 {pct(sizes, 0.95)}"
        f" | tok mean {sum(toks) // max(len(toks), 1)} p95 {pct(toks, 0.95)}"
        f" | coverage {result['coverage'] * 100:.0f}%"
        f" | comments {kept_c}/{total_c}"
        f" | attributes {kept_a}/{total_a}"
    )


# --------------------------------------------------------------------------
# entry
# --------------------------------------------------------------------------


def collect(path: Path, max_files: int, largest: bool, every: int) -> list[Path]:
    if path.is_file():
        return [path]
    files = sorted(p for p in path.rglob("*.rs") if "target" not in p.parts)
    if every > 0:
        # Deterministic spread across the tree instead of a size-biased slice.
        return files[::every][:max_files]
    files.sort(key=lambda p: p.stat().st_size, reverse=largest)
    return files[:max_files]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path, help="file or directory to inspect")
    parser.add_argument(
        "--variant",
        choices=["naive", "current", "cast", "all"],
        default="all",
    )
    parser.add_argument(
        "--budget",
        type=int,
        default=2000,
        help="cAST budget in non-whitespace chars (default 2000)",
    )
    parser.add_argument("--show", action="store_true", help="print every chunk")
    parser.add_argument(
        "--summary",
        action="store_true",
        help="one CSV row per file plus an aggregate, instead of chunk tables",
    )
    parser.add_argument("--max-files", type=int, default=5)
    parser.add_argument("--largest", action="store_true")
    parser.add_argument(
        "--every",
        type=int,
        default=0,
        help="take every Nth file in path order (deterministic sample)",
    )
    args = parser.parse_args()

    files = collect(args.path, args.max_files, args.largest, args.every)
    if not files:
        print("no .rs files found")
        return 1

    wanted = (
        ["naive", "current", "cast"] if args.variant == "all" else [args.variant]
    )

    totals: dict[str, dict] = {}
    if args.summary:
        print("file,variant,chunks,tok_mean,tok_p95,coverage_pct,comments,attributes")

    for file in files:
        src = file.read_bytes()
        text = src.decode("utf8", "replace")
        if not args.summary:
            print(f"\n=== {file} ({len(text.splitlines())} lines) ===")
        for variant in wanted:
            try:
                if variant == "naive":
                    chunks = naive_chunks(text)
                elif variant == "current":
                    chunks = current_chunks(text)
                else:
                    chunks = cast_chunks(src, args.budget)
            except Exception as exc:  # keep the lab alive when one variant breaks
                print(f"\n{variant}: failed - {type(exc).__name__}: {exc}")
                continue

            if not args.summary:
                report(variant, src, chunks, args.show)
                continue

            stats = summarize(src, chunks)
            kept_c, total_c = stats["comments"]
            kept_a, total_a = stats["attrs"]
            print(
                f"{file.name},{variant},{stats['n']},{stats['tok_mean']},"
                f"{stats['tok_p95']},{stats['coverage'] * 100:.0f},"
                f"{kept_c}/{total_c},{kept_a}/{total_a}"
            )
            total = totals.setdefault(
                variant,
                {
                    "files": 0,
                    "chunks": 0,
                    "tok_mean": 0,
                    "tok_p95": 0,
                    "coverage": 0.0,
                    "c_kept": 0,
                    "c_total": 0,
                    "a_kept": 0,
                    "a_total": 0,
                },
            )
            total["files"] += 1
            total["chunks"] += stats["n"]
            total["tok_mean"] += stats["tok_mean"]
            total["tok_p95"] += stats["tok_p95"]
            total["coverage"] += stats["coverage"]
            total["c_kept"] += kept_c
            total["c_total"] += total_c
            total["a_kept"] += kept_a
            total["a_total"] += total_a

    if args.summary:
        print()
        for variant, total in totals.items():
            files_done = max(total["files"], 1)
            print(
                f"{variant}: files {total['files']}"
                f" | chunks {total['chunks']}"
                f" | tok mean {total['tok_mean'] // files_done}"
                f" p95 {total['tok_p95'] // files_done}"
                f" | coverage {total['coverage'] / files_done * 100:.0f}%"
                f" | comments {total['c_kept']}/{total['c_total']}"
                f" | attributes {total['a_kept']}/{total['a_total']}"
            )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
