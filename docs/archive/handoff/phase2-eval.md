# Phase 2 — evaluation design for relationship-aware retrieval

The current bench answers "did we find `fn foo`". Graph retrieval returns sets of
related symbols, so grading it with the existing metric would make it look worse
by construction. This note defines the smallest honest replacement.

## 0. Cheap diagnostic before building anything — DONE

**Outcome (2026-11-25): for module-page generation, gaps are page
scope/coverage, not missing relationships; graph retrieval is not the fix
there.** This is scoped — multi-hop Q&A, change impact, and cross-file
synthesis remain separate questions with their own gates. See
[`diagnostic-a.md`](diagnostic-a.md).

With a full-repo index, four of five module pages drew all eight context chunks
from their own files; the fifth mixed three parent-file chunks with related
code. Pages were grounded and every citation valid. The computed symbol gaps
are unmentioned submodule/large-file items, not symbols a page claim needed.
Earlier missing-context runs were corpus-sampling artifacts: a 1/20 sample
omitted the modules, and a union corpus over-focused on them.

Original gate, kept for the record: generate five module pages with the current
best stack, classify each failure as *missing context* or *bad synthesis*; if
mostly synthesis, do not start Phase 2.

## 1. Relation questions with graph-derived ground truth

30 questions, generated from a code graph rather than written by hand:

| type | count | example | ground truth |
|---|---|---|---|
| callers | 10 | "which functions call `X`?" | transitive-1 callers of X |
| implementors | 10 | "which types implement `T`?" | impl set of T |
| dependencies | 10 | "what does `X` need to work?" | direct callees + field types |

Ground truth source: `rust-analyzer scip .` produces exact symbol references.

**Filter before generating**, otherwise the ground truth is inflated:

- same workspace only; exclude vendored and generated code
- exclude test modules unless the question is about tests
- exclude macro expansions and doc-comment references
- require ≥3 ground-truth items per question, so a single lucky chunk cannot
  saturate the metric

## 2. Metrics — set-based, not top-1

| metric | definition |
|---|---|
| set recall | share of the ground-truth set present in the retrieved context, at a fixed token budget |
| set precision | share of retrieved tokens attributable to the ground-truth set |
| relation completeness | for caller/callee questions, whether *both* endpoints appear |
| negative accuracy | on nonexistent symbols, correct answer is "not found" |

The token budget must be identical for every system compared (start at 4,000,
matching typical generation context).

## 3. Baseline fairness

Dense retrieval cannot return a set, so it will "lose" a set-recall metric by
construction. Do not let that be the finding:

- give the dense baseline the same token budget and its own top-k
- run the baseline with the strongest current stack: `voyage-context-4`
  embeddings and the reranker enabled (`DEEPWIKI_RERANK_ENABLED=1`). Comparing
  against an un-reranked baseline would overstate the graph's contribution
- report both systems' **set recall and set precision**
- report how many ground-truth items the baseline never had a chance to return
  because they were not in the top-20

A graph system that only wins by being allowed to return more items is not a
win.

## 4. Page-level check

Five modules, generated from each system's context:

- **objective:** citation validity; coverage of the module's public symbols
- **secondary:** blind, order-swapped preference between systems
- **not used:** raw judge scores without order swapping

We already measured that the judge returns ties most of the time (4 vs 3, 3 ties
across ten modules), so it cannot carry the decision alone.

## 5. Controls

- **Negative set:** ten questions about symbols that do not exist. A good system
  says so; a lexical retriever confidently returns neighbours.
- **Floor:** the existing single-function set. The graph system must not regress
  it.
- **Shuffled ground truth:** pair questions with the wrong answer sets. Should
  score ~0, otherwise the metric is broken.

## 6. Build order

1. Diagnostic (§0).
2. SCIP index + filters; verify ground-truth sets by hand on 5 questions.
3. Generate the 30 questions; run the dense baseline; record its numbers
   *before* building graph retrieval.
4. Prototype graph retrieval on one module; confirm the pipeline can return
   related symbols at all.
5. Full comparison, then decide.

## 7. Open decisions

- **Graph representation:** symbol-level (functions, types, impls) versus
  file/module-level (imports, `mod` tree). Symbol-level is the right target for
  architecture questions; file-level is much cheaper.
- **Subgraph selection:** neighbourhood expansion around a seed symbol versus
  community detection per module.
- **Serialization:** how a subgraph becomes prompt text without exploding the
  token budget — signatures plus call edges, or full bodies for the core nodes
  only.
- **Evaluation cost:** SCIP indexing `codex-rs` may take minutes and a few GB;
  measure before committing the team to it.

## 8. What would make this worth doing

A clear result on §2's set recall, with the dense baseline given a fair token
budget, plus at least one page-level improvement that is visible without the
judge. Anything less should send the work back to the diagnostic rather than
into production.
