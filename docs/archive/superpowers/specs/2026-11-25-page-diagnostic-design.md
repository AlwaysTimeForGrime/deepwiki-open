# Design — retrieval-backed page diagnostic (Phase 2 gate)

**Date:** 2026-11-25
**Status:** approved in conversation; this is the written form.
**Scope:** small change to the offline harness. No production defaults change.

## Intent

Decide whether generated module pages fail because the prompt lacked relevant
code (*missing context*) or because the model had the code and still wrote a
weak page (*bad synthesis*). Only the first failure mode justifies building
graph retrieval. This is the gate in `docs/handoff/phase2-eval.md` §0.

## Why the existing harness cannot answer it

`scripts/eval_generation.py` builds context by concatenating every file in the
module until the token budget (`build_context`, lines 102–122). It never
retrieves, so it cannot distinguish "the symbol was not in the prompt" from
"synthesis ignored it".

## Chosen approach

Add an opt-in `--retrieval` mode to `eval_generation.py`:

1. Build the structured corpus exactly as the retrieval bench does
   (`rust_files(repo, stride=20)`, `structural_chunks(..., budget=1400)`), so
   the existing content-keyed `voyage-context-4` embeddings are reused from
   `scripts/.cache` without re-embedding.
2. Embed one query per module with `input_type="query"` (contextualized
   endpoint), rank by cosine, rerank the top 20 with Voyage `rerank-3-lite`,
   keep the runtime's `top_n=8`.
3. Format the kept chunks as `## path:start-end` + body until the generation
   token budget.
4. Extract the module's top-level symbols with tree-sitter and record, for
   each, whether it appears in the retrieved context and whether it appears in
   the generated page.

Classification then follows mechanically:

| in context | in page | label |
|---|---|---|
| no | no | missing context |
| yes | no | bad synthesis |
| yes | yes | covered |

The pages are still read manually; the table only removes guesswork about
what the model was given.

## Alternatives considered

- **Run the real backend and wiki task on a small repo.** Most faithful, but
  needs indexing, task wiring and a server run; more moving parts for a
  classification question.
- **Read five existing pages and guess.** No record of what context the model
  saw; cannot separate the two failure modes honestly.

## Non-goals

- No graph construction, SCIP index, Neo4j or Qdrant.
- No change to production chunking, embedding, retrieval or reranker defaults.
- No CodeWikiBench/RepoDoc adoption in this step.
- No local-model integration; the harness keeps its current providers.

## Success and decision rule

Five modules from `codex-rs`, one page each, written to
`scripts/.cache/diagnostic/` together with contexts and a symbol table.
Then a half-page note in `docs/handoff/diagnostic-a.md`.

- **Majority missing context** → proceed to the SCIP relation-question set.
- **Majority bad synthesis** → stop; bank Phase 1 and do not build graph
  retrieval.
- **Mixed** → pick the smallest module set where missing context dominates
  before committing to Phase 2.

## Risks and limits

- Retrieval here approximates production; it does not run the backend's
  database path. The approximation is adequate for classification, not for
  absolute quality claims.
- Symbol extraction covers top-level items only; nested helpers are read
  manually.
- Five modules is a diagnostic, not a benchmark. No confidence intervals and
  no claims beyond the decision.
