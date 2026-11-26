# Diagnostic A — is page quality relationship-limited?

**Result: no, not for module-page generation. The gaps are page scope and
coverage, not missing relationships.** This is a scoped result: it does not
test multi-hop Q&A, change impact, or cross-file architecture synthesis.

Run: five modules from `codex-rs` at `f67868d050`, full-repo index (6,183
files), `voyage-context-4` at 1024d, `rerank-3-lite` (top 20 → 8), 1,400-char
chunks, 6,000-token generation budget, `gpt-5.4-mini`. Full-index embedding
cache: `corpus-structured-1400-1400-context-d1024-03b0f7d31be0e75c.pkl`
(597 MB). The diagnostic JSON is `scripts/.cache/diagnostic-full.json`.

| module | own-module chunks | covered | in context, not named | not in context | valid citations |
|---|---|---|---|---|---|
| `agent-graph-store/src` | 8/8 | 10 | 1 | 0 | 8/8 |
| `core/src/thread_manager` | 8/8 | 15 | 28 | 51 | 8/8 |
| `ext/mcp/src/plugin` | 7/8 | 7 | 5 | 14 | 6/6 |
| `protocol/src/openai_models` | 3/8 | 15 | 25 | 58 | 8/8 |
| `tui/src/resume_picker` | 8/8 | 9 | 24 | 173 | 7/7 |

"Own-module chunks" counts context headers inside the page unit (`foo.rs` plus
`foo/`). The three symbol columns count every top-level item: *covered* means
named in the page, *in context, not named* means available but omitted, and
*not in context* means it was never retrieved. **None of these columns is an
error count.** A 200-word page cannot name 94–206 items.

## What the pages show

Every page is grounded: all citations resolve, and spot checks match the source
(for example `ReasoningEffort`'s variants and `ThreadManagerState`'s fields).
No page makes a claim that requires a symbol absent from its context.

The residual gap is coverage, not relationships:

- `agent-graph-store` is effectively complete at 10/11.
- `thread_manager`, `plugin` and `resume_picker` retrieve their module's own
  file(s); the unseen items are unmentioned submodule, helper or test items in
  a 200-word overview.
- `openai_models` is the weakest: only three of eight chunks come from the
  module, and the page leans on the parent file's re-exports and core types.
  The 58 unseen items are mostly submodule items. That is still within-module
  scope, not a cross-file relationship gap.

## Decision

The diagnostic does **not** justify graph retrieval *for this page task*. It
does not show that graphs are a dead end; it shows that the current page
failures are not relationship-shaped. If comprehensive module pages are the
goal, the cheap levers are page length, including the page's own file set (or
its submodules), and path-aware retrieval — none of which require a code graph.

Other tasks — multi-hop code Q&A, change impact, cross-file architecture
synthesis — remain separate questions. Do not start Phase 2 from this evidence;
start it when one of those tasks creates relationship-shaped demand, and give it
its own gate.

## Why the first runs were wrong

Two earlier runs are not evidence:

1. **Stride-20 sample:** the corpus omitted most module files, so 4/5 pages had
   zero own-module chunks. That manufactured a missing-context result.
2. **Union corpus (sample + five modules):** the modules were over-represented,
   so all five pages got 8/8 own-module chunks. That proved availability, not
   ranking under competition.

Only the full index lets the module files compete with the whole repository.

## Limits

Five modules, one run, 200-word pages. The query is `Module: path` plus the
file list, not the full production page prompt; it is module-centric by design.
The full index is pinned to `codex-rs` commit `f67868d050`; any source change
invalidates the grouped cache as a whole.
