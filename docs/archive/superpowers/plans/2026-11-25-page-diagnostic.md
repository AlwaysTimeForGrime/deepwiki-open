# Retrieval-Backed Page Diagnostic Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add an opt-in retrieval context mode to `scripts/eval_generation.py` and use it to classify five generated module pages as missing-context or bad-synthesis failures.

**Architecture:** Reuse the retrieval bench's structured corpus and cached `voyage-context-4` document vectors, embed one query per module with `input_type="query"`, rerank the top 20 with `rerank-3-lite`, and assemble the runtime's top 8 into the page prompt. Separately extract the module's top-level Rust symbols and record whether each appears in the retrieved context and in the generated page.

**Tech Stack:** Python 3.12, tree-sitter Rust, NumPy, tiktoken, Voyage contextual embeddings and reranker, OpenAI `gpt-5.4-mini` for generation.

**Spec:** `docs/superpowers/specs/2026-11-25-page-diagnostic-design.md`

## Global Constraints

- No production defaults change: chunking, embedding, retrieval, reranker config, and `api/` runtime code stay untouched.
- No graph construction, SCIP, Neo4j, Qdrant, or CodeWikiBench in this plan.
- Chunk budget `1400` non-whitespace chars; generation budget `6000` cl100k tokens; `voyage-context-4` at `1024` dims; `rerank-3-lite` with `candidates=20`, `top_n=8`.
- Reuse `scripts/.cache` content-keyed embeddings; a cache miss that would re-embed the corpus must be visible in output, not silent.
- Unit tests must not call the network. Live API calls happen only in Task 4.
- Run Python through `api\.venv\Scripts\python.exe` and tests through that interpreter.

## Review Focus

- A module directory with no direct `*.rs` files must produce an empty symbol list, not a crash.
- Non-UTF8 source must parse as bytes and read with `errors="replace"`.
- Symbol matching must be identifier-exact: `Foo` must not be satisfied by `FooBar`.
- A missing `VOYAGE_API_KEY` or reranker failure must fail open to cosine order and mark reranking as off in the output.
- A cache miss must print the number of chunks being embedded so a 310-file re-embed is never mistaken for a hit.

---

### Task 1: Symbol extraction and coverage

**Files:**
- Modify: `scripts/eval_generation.py` (helpers near `impl_share`)
- Test: `tests/backend/rag/test_diagnostic.py` (create)

**Interfaces:**
- Produces: `module_symbols(directory: Path) -> list[dict]` where each dict has `name`, `file`, `start`, `end`.
- Produces: `symbol_coverage(symbols: list[dict], context: str, page: str) -> list[dict]`, which adds `in_context: bool`, `in_page: bool`, `status: str` (`covered`, `missing_context`, `bad_synthesis`).

- [ ] **Step 1: Write the failing test**

```python
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts"))

import eval_generation


def test_module_symbols_reads_top_level_items(tmp_path):
    (tmp_path / "lib.rs").write_text(
        "pub struct Alpha;\n"
        "pub fn beta() {}\n"
        "impl Alpha { fn helper() {} }\n"
        "mod inner { fn nested() {} }\n",
        encoding="utf8",
    )

    names = {symbol["name"] for symbol in eval_generation.module_symbols(tmp_path)}

    assert names == {"Alpha", "beta"}


def test_symbol_coverage_separates_missing_context_from_bad_synthesis():
    symbols = [{"name": "Alpha"}, {"name": "beta"}, {"name": "gamma"}]

    rows = eval_generation.symbol_coverage(
        symbols, context="Alpha beta", page="Alpha"
    )

    by_name = {row["name"]: row["status"] for row in rows}
    assert by_name == {
        "Alpha": "covered",
        "beta": "bad_synthesis",
        "gamma": "missing_context",
    }


def test_symbol_matching_is_identifier_exact():
    rows = eval_generation.symbol_coverage(
        [{"name": "Foo"}], context="FooBar", page="FooBar"
    )

    assert rows[0]["in_context"] is False
    assert rows[0]["in_page"] is False
```

- [ ] **Step 2: Run test to verify it fails**

Run: `api\.venv\Scripts\python.exe -m pytest tests/backend/rag/test_diagnostic.py -v -p no:cacheprovider`
Expected: FAIL with `AttributeError: module 'eval_generation' has no attribute 'module_symbols'`.

- [ ] **Step 3: Implement the helpers**

Add to `scripts/eval_generation.py`:

```python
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
```

- [ ] **Step 4: Run test to verify it passes**

Run: `api\.venv\Scripts\python.exe -m pytest tests/backend/rag/test_diagnostic.py -v -p no:cacheprovider`
Expected: 3 passed.

- [ ] **Step 5: Commit**

```bash
git add scripts/eval_generation.py tests/backend/rag/test_diagnostic.py
git commit -m "feat(eval): extract module symbols and classify context coverage"
```

---

### Task 2: Query, ranking, reranking and context assembly

**Files:**
- Modify: `scripts/eval_generation.py`
- Test: `tests/backend/rag/test_diagnostic.py`

**Interfaces:**
- Produces: `module_query(repo: Path, module: Path) -> str`
- Produces: `rank_chunks(corpus: list[dict], vectors, query_vector, candidates: int = 20) -> list[int]`
- Produces: `apply_rerank(query: str, chunks: list[dict], order: list[int], reranker, keep: int = 8) -> list[dict]`
- Produces: `assemble_context(chunks: list[dict], budget: int) -> tuple[str, int]`

- [ ] **Step 1: Write the failing tests**

```python
import numpy as np


def test_module_query_names_the_module_and_files(tmp_path):
    module = tmp_path / "core" / "src"
    module.mkdir(parents=True)
    (module / "b.rs").write_text("", encoding="utf8")
    (module / "a.rs").write_text("", encoding="utf8")

    query = eval_generation.module_query(tmp_path, module)

    assert "Module: core/src" in query
    assert "- core/src/a.rs" in query
    assert query.index("a.rs") < query.index("b.rs")


def test_rank_chunks_orders_by_cosine_and_caps_candidates():
    corpus = [{"text": "a"}, {"text": "b"}, {"text": "c"}]
    vectors = np.array([[1.0, 0.0], [0.0, 1.0], [0.7, 0.7]], dtype=np.float32)

    order = eval_generation.rank_chunks(
        corpus, vectors, np.array([1.0, 0.0], dtype=np.float32), candidates=2
    )

    assert order == [0, 2]


def test_apply_rerank_keeps_configured_prefix():
    chunks = [{"text": "a"}, {"text": "b"}, {"text": "c"}]

    class Fake:
        def reorder(self, query, documents):
            return [2, 0, 1]

    kept = eval_generation.apply_rerank("q", chunks, [0, 1, 2], Fake(), keep=2)

    assert [chunk["text"] for chunk in kept] == ["c", "a"]


def test_apply_rerank_falls_back_to_order_without_reranker():
    chunks = [{"text": "a"}, {"text": "b"}]

    kept = eval_generation.apply_rerank("q", chunks, [1, 0], None, keep=1)

    assert [chunk["text"] for chunk in kept] == ["b"]


def test_assemble_context_stops_at_the_token_budget():
    chunks = [
        {"text": "x" * 40, "file": "a.rs", "start": 1, "end": 2},
        {"text": "y" * 40, "file": "b.rs", "start": 3, "end": 4},
    ]

    context, used = eval_generation.assemble_context(chunks, budget=25)

    assert "## a.rs:1-2" in context
    assert "b.rs" not in context
    assert used <= 25
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `api\.venv\Scripts\python.exe -m pytest tests/backend/rag/test_diagnostic.py -v -p no:cacheprovider`
Expected: FAIL with missing `module_query` / `rank_chunks` / `apply_rerank` / `assemble_context`.

- [ ] **Step 3: Implement the four functions**

`module_query`: relative POSIX path plus sorted direct `*.rs` links.
`rank_chunks`: normalize rows, dot with the query vector, argsort descending, slice to `candidates`.
`apply_rerank`: take `documents = [chunks[i] for i in order]`, wrap each as `SimpleNamespace(text=...)`, call `reranker.reorder(query, documents)` when the reranker exists, map the returned positions back to `documents`, and keep the prefix; without a reranker, keep `order[:keep]`.
`assemble_context`: format `## {file}:{start}-{end}\n{text}\n`, add while the running `len(ENC.encode(body))` stays within `budget`.

Do not call the network in these functions.

- [ ] **Step 4: Run tests to verify they pass**

Run: `api\.venv\Scripts\python.exe -m pytest tests/backend/rag/test_diagnostic.py -v -p no:cacheprovider`
Expected: 8 passed.

- [ ] **Step 5: Commit**

```bash
git add scripts/eval_generation.py tests/backend/rag/test_diagnostic.py
git commit -m "feat(eval): rank, rerank and assemble retrieval context"
```

---

### Task 3: Wire `--retrieval` into the generation script

**Files:**
- Modify: `scripts/eval_generation.py`
- Test: `tests/backend/rag/test_diagnostic.py`

**Interfaces:**
- Produces: `build_diagnostic_corpus(repo: Path, stride: int, chunk_budget: int) -> list[dict]`
- Produces: `corpus_vectors(corpus: list[dict], model: str, dimensions: int, tpm: int, chunk_budget: int)`
- Produces: `query_vector(text: str, model: str, dimensions: int, tpm: int)`
- Consumes: everything from Tasks 1–2.

- [ ] **Step 1: Write the failing tests**

```python
def test_build_diagnostic_corpus_uses_relative_paths(tmp_path):
    (tmp_path / "a.rs").write_text("pub fn alpha() {}\n", encoding="utf8")
    (tmp_path / "skip.txt").write_text("not rust\n", encoding="utf8")

    corpus = eval_generation.build_diagnostic_corpus(tmp_path, stride=1, chunk_budget=1400)

    assert corpus
    assert all(chunk["file"] == "a.rs" for chunk in corpus)
    assert all("text" in chunk for chunk in corpus)


def test_empty_module_has_no_symbols(tmp_path):
    assert eval_generation.module_symbols(tmp_path) == []


def test_build_diagnostic_corpus_handles_non_utf8(tmp_path):
    (tmp_path / "a.rs").write_bytes(b"pub fn alpha() {} // \xff\xfe\n")

    corpus = eval_generation.build_diagnostic_corpus(tmp_path, stride=1, chunk_budget=1400)

    assert corpus
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `api\.venv\Scripts\python.exe -m pytest tests/backend/rag/test_diagnostic.py -v -p no:cacheprovider`
Expected: FAIL with missing `build_diagnostic_corpus`.

- [ ] **Step 3: Implement the retrieval glue and CLI flag**

Add `--retrieval` (`store_true`), `--stride` (`20`), `--chunk-budget` (`1400`), `--voyage-model` (`voyage-context-4`), `--voyage-dimensions` (`1024`), `--tpm` (`600_000`).

`build_diagnostic_corpus`: call `rust_files(repo, stride)` and `structural_chunks`, store `file` as a POSIX relative path.

`corpus_vectors`: group with `group_corpus`, call `embed_groups_cached` with key `f"corpus-structured-{chunk_budget}-{chunk_budget}"`, `input_type="document"`, then scatter and normalize. Compare the set of matching cache files before and after the call to print hit or miss. Print `embedded {len(corpus)} chunks (cache miss)` when the returned vector cache file did not exist before the call; otherwise print `loaded {len(corpus)} chunks (cache hit)`.

`query_vector`: `embed_groups_cached("diagnostic-queries", [[text]], model, "query", tpm, dimensions)`, then normalize the single vector.

In `main`, when `--retrieval`:
- build corpus and vectors once before the module loop;
- for each module, build `module_symbols`, `module_query`, rank top 20 by cosine, rerank with `VoyageReranker(model="rerank-3-lite", candidates=20, top_n=8)` when `VOYAGE_API_KEY` exists, assemble context at `--budget`, generate one page, compute `symbol_coverage` and `groundedness`;
- write `{"module", "context", "page", "symbols", "groundedness", "rerank"}` to `--out`, where `rerank` is true only when a reranker instance was actually used; change the argparse default for `--out` to `None` and resolve it to `scripts/.cache/diagnostic.json` in retrieval mode, otherwise `scripts/.cache/generation.json`;
- print one line per module: symbols covered / total, citation validity, reranker on/off.

Keep the existing two-variant judge path unchanged when `--retrieval` is absent.

- [ ] **Step 4: Run tests and a no-network smoke check**

Run: `api\.venv\Scripts\python.exe -m pytest tests/backend/rag/test_diagnostic.py -v -p no:cacheprovider`
Expected: 11 passed.

Run: `api\.venv\Scripts\python.exe scripts\eval_generation.py --help`
Expected: exits 0 and lists `--retrieval`.

- [ ] **Step 5: Commit**

```bash
git add scripts/eval_generation.py tests/backend/rag/test_diagnostic.py
git commit -m "feat(eval): add retrieval-backed generation diagnostic"
```

---

### Task 4: Run the diagnostic and write the result note

**Files:**
- Create: `docs/handoff/diagnostic-a.md`
- Output (gitignored): `scripts/.cache/diagnostic.json`

- [ ] **Step 1: Run five modules with retrieval**

Run:

```bash
api\.venv\Scripts\python.exe scripts\eval_generation.py C:\Projects\codex\codex-rs \
    --modules 5 --retrieval --stride 20 --chunk-budget 1400 \
    --out scripts/.cache/diagnostic.json
```

Expected: five modules, one page each, cache hit for the corpus, and a symbol-coverage table. Record the module list and whether the reranker was on.

- [ ] **Step 2: Read the pages and classify**

For each module, use the symbol table as evidence, then read the page for failures the table cannot see (wrong claims, missing interactions, shallow synthesis). Classify the dominant failure per module.

- [ ] **Step 3: Write `docs/handoff/diagnostic-a.md`**

Include: modules and selection, retrieval stack and cache status, per-module classification, the decision-rule outcome, and limits (five modules, approximate retrieval). Keep it to half a page plus the table.

- [ ] **Step 4: Commit**

```bash
git add docs/handoff/diagnostic-a.md
git commit -m "docs: retrieval-backed page diagnostic result"
```

---

### Task 5: Update the handoff

**Files:**
- Modify: `HANDOFF.md`
- Modify: `docs/handoff/phase2-eval.md` (§0 outcome)

- [ ] **Step 1: Record the outcome**

In `HANDOFF.md`, set the Phase 2 status to the diagnostic outcome and link `docs/handoff/diagnostic-a.md`. In `phase2-eval.md`, mark §0 done and state whether the project advances to the relation-question set.

- [ ] **Step 2: Verify the full suite**

Run: `api\.venv\Scripts\python.exe -m pytest tests -q -p no:cacheprovider`
Expected: all pass, 2 network tests skipped.

- [ ] **Step 3: Commit**

```bash
git add HANDOFF.md docs/handoff/phase2-eval.md
git commit -m "docs: record diagnostic outcome and Phase 2 gate"
```
