# Diagnostic A — is page quality retrieval-limited?

**Result: no. The graph-retrieval gate does not open.**

Run: five modules from `codex-rs` at `f67868d050`, full-repo index (6,183
files), `voyage-context-4` at 1024d, `rerank-3-lite` (top 20 → 8), 1,400-char
chunks, 6,000-token generation budget, `gpt-5.4-mini`. Full-index embedding
cache: `corpus-structured-1400-1400-context-d1024-03b0f7d31be0e75c.pkl`
(597 MB). The diagnostic JSON is `scripts/.cache/diagnostic-full.json`.

| module | own-module chunks in top 8 | symbols named in page | valid citations |
|---|---|---|---|
| `agent-graph-store/src` | 8/8 | 8/11 | 7/7 |
| `core/src/thread_manager` | 8/8 | 16/94 | 3/3 |
| `ext/mcp/src/plugin` | 7/8 | 7/26 | 5/5 |
| `protocol/src/openai_models` | 3/8 | 26/98 | 3/3 |
| `tui/src/resume_picker` | 8/8 | 11/206 | 6/6 |

"Own-module chunks" counts context headers inside the page unit (`foo.rs` plus
`foo/`). "Symbols named" is diagnostic only: a 200-word page cannot mention a
94- or 206-item module.

## What the pages show

Retrieval reached the module's own definitions in every case: four modules
filled all eight context slots from their own files, and `openai_models` mixed
three parent-file chunks with related protocol code. The pages are grounded —
every citation is valid, and spot checks match the source (for example,
`ReasoningEffort`'s variants and `ThreadManagerState`'s fields). No page failed
because a needed symbol was absent from the context.

The dominant limit is page length, not retrieval: a 200-word page cannot cover
94–206 top-level items. That is a synthesis/coverage question, not a
relationship-context question.

## Why the first runs were wrong

Two earlier runs are not evidence:

1. **Stride-20 sample:** the corpus omitted most module files, so 4/5 pages had
   zero own-module chunks. That manufactured a missing-context result.
2. **Union corpus (sample + five modules):** the modules were over-represented,
   so all five pages got 8/8 own-module chunks. That proved availability, not
   ranking under competition.

Only the full index lets the module files compete with the whole repository.
It is the run above.

## Decision

The diagnostic does **not** justify graph retrieval. If documentation quality
needs work, the cheap levers are page budget/length and, if retrieval still
misses files in longer prompts, path-aware metadata or a guaranteed page-file
prefix — none of which require a code graph. Phase 2 should stop here unless a
different question (multi-hop code Q&A, change impact) creates demand.

## Limits

Five modules, one run, 200-word pages. The query is `Module: path` plus the
file list, not the full production page prompt; it is module-centric by design.
The full index is pinned to `codex-rs` commit `f67868d050`; any source change
invalidates the grouped cache as a whole.
