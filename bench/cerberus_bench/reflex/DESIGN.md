#

## Design Commentary

source snapshot + SCIP + LSP + saved runtime traces
                        ↓
         collect and normalize evidence
                        ↓
           derive graph facts and edges
                        ↓
             validate the whole graph
                        ↓
               publish to RelateDB

Make the VM an asynchronous evidence annotator, not a prerequisite for graph traversal.

My proposed design for Cerberus:

Base graph: Immediately available from previously minted static evidence.
VM worker: Runs independently, collecting fine-grained runtime observations.
Annotation layer: Associates VM observations with existing graph identities.
Graph reader: Traverses immediately, incorporating whatever validated annotations are available.
Reconciliation: Publishes new evidence without interrupting active traversals.

The crucial distinction is between graph truth and runtime evidence.

CALLS edge:
  static: resolved
  runtime: pending
  observed_count: unknown
  vm_revision: null

  CALLS edge:
  static: resolved
  runtime: observed
  observed_count: 14
  vm_revision: 42

## Performance Data (Preliminary) Core Pipeline

```markdown
stage            time    %total

─────────────────────────────────
references       7.9s   12.3%
runtime_sig      4.9s    7.6%
callshape        4.5s    7.0%
spans            4.5s    6.9%
external         4.2s    6.6%
structure        4.1s    6.4%
chunks           3.9s    6.1%
context          3.7s    5.7%
cpg              3.5s    5.5%
params           3.3s    5.1%
imports          3.0s    4.6%
arityaudit       2.8s    4.4%
stubresolve      2.5s    3.9%
embed            2.3s    3.5%
external_scip    1.8s    2.8%
scipgen          1.5s    2.3%
nodes            1.4s    2.2%
calls            1.5s    2.4%
enrich           1.5s    2.3%
verify           1.4s    2.2%
─────────────────────────────────
total           64.4s```

## Performance Data (Preliminary) Auxiliary

| Optional extra | Estimated cost | Status |
| -------------- | -------------- | ------ |
| **LLM audit** (`audit.py --write`) | ~200 judgments ÷ 6 workers × ~2–4s/call ≈ **1–3 min** | Separate command; requires `OPENAI_API_KEY` |
| **GDS analytics** (`--gds` flag) | Not run; `gds.cypher` statements, likely seconds | Optional flag |
| **Runtime traces** (MonkeyType/RightTyper over pytest) | Suite ran 17s; traced ~2× overhead ≈ **30–60s** + stamp pass | Tooling exists, not wired into build |
| **CALLS_RUNTIME edges** (`trace.py`) | Not in `STEPS` at all | Separate stage, unmeasured |

~64s to a verified, embedded, signature-annotated graph; roughly 2-4 min more if you count LLM audit verdicts; runtime-observed types would add ~1 min of tracing plus a stamp pass.

## Observations on Performance

No single bottleneck — costs are flat (1.4–7.9s); the pipeline is DB-roundtrip-bound, not compute-bound. references leads at 12% likely due to the largest edge volume (1,733 external + 1,376 internal refs).
scipgen at 1.5s — pyrefly's Rust check is genuinely that fast; the earlier assumption that indexing dominates was wrong.
external (LSP) at 4.2s for the full ~700-function pass — your pyrefly build's LSP fixes are paying off; this used to be the long pole.
Fixed overhead per stage is ~1–1.5s (Python startup + neo4j driver connect), so ~19 stages × ~1.3s ≈ 25s is pure process-spawn overhead — a merged in-process runner could roughly halve wall time if it ever matters.

## On The Use of LLMs

Do not simply, feed an LLM with all our data, that is a cost in time/money and effort. Our weaknesses in determining intent, context, and semantics can be mitigated by using an LLM to help us make decisions.

Make the model a semantic ambiguity resolver.

Give it:

The unresolved question.
Relevant source spans.
Static-analysis findings.
Runtime observations, if available.
Candidate interpretations.

It must return a json structured response object with the following fields:
{
  "prompt": "Does Parser inherit from BaseParser?",
  "subject": "Parser",
  "predicate": "IS_A",
  "object": "BaseParser",
  "language": "python",
  "context": ["ev:12", "ev:19"],
  "conditions": [],
  "reason": "Parser directly inherits from BaseParser.",
  "evidence": ["ev:12"],
  "counterevidence": []
  "verdict": RECOMMEND,
}

This is the sort of model I want to build. I am flexible on the exact structure, but the idea is to use an LLM to help us make better decisions.

The LLM is allowed to make decisions based on the evidence provided. And also allowed to return an empty response.

Crucially, distinguish inferred relationships from verified relationships.

The goal isn't to eliminate uncertainty. It's to make Cerberus intelligent enough to recognize exactly where its deterministic knowledge ends.

### Current LLM touchpoints

What each LLM call sends today, and what it returns:

| Call site | Transport | Sends | Returns |
| --- | --- | --- | --- |
| `reflex/audit.py` | OpenAI chat, temp 0 | One claim (`caller calls callee at line N`), the call-site line, caller body (≤120 lines / 3500 chars), callee def snippet for internal `CALLS` or just the qualified name for `CALLS_EXTERNAL` | `{verdict: holds\|suspect, reason ≤12w}` |
| `reflex/annotate.py` | OpenAI chat, temp 0 | Unit name, file, signature, enclosing class, ≤8 calls + ≤8 callers, function body ≤4000 chars | `{role, purpose ≤20w}` |
| `LiveGenerator` (`live_transports`) | OpenAI chat | System: cite every claim `file:start-end`; user: retrieved `[i] file:start-end` chunks + question (`runners/generate.py::build_prompt`) | Free-text cited explanation |
| `LiveDecisionProvider` | Perplexity Decisions API | Pointwise: `state` = chunk text, one `noul` question per chunk. Packed: numbered `[chunk_NN]` blocks, one question per chunk | Probability per question → `DecisionScore` |
| `LiveReranker` | Voyage rerank-3 | Query + candidate texts. `runners/rerank.py` sends chunk text; `graphrag.py --rerank` sends `context + text` for top-30 | Reordered candidates |

Embedding APIs (not chat LLMs, same env keys): voyage-4-large embeds `context + text` per chunk / raw query; pplx-embed-v2-context embeds raw chunk text grouped by file / query.

**Gap vs the resolver model above:** every current call site is a degenerate resolver — binary verdicts, no abstention, no evidence IDs, no inferred-vs-verified distinction. The judge never sees external callee source, which is why `CALLS_EXTERNAL` suspect rates (~44%) conflate "wrong target" with "unverifiable qualified-name convention." Payload shapes also vary arbitrarily: audit/annotate get graph facts + truncated source; decide/rerank/generate get chunk text only; nothing sends full-file context.

### TBD Weak embedder + strong reranker

Hypothesis: a cheap contextual embedder for recall + a strong reranker for precision beats a large embedder alone, at lower cost and latency.

Measured on 100 docstring-derived questions, top_k 30, chunk-overlap hits (`graphrag.py`):

| Arm | r@1 | r@5 | r@10 |
| --- | --- | --- | --- |
| voyage-4-large | 0.940 | 0.990 | 0.990 |
| pplx-embed-v2-context-0.6b | 0.630 | 0.870 | 0.920 |
| pplx-0.6b + rerank-3 | **0.960** | 0.960 | 0.970 |
| voyage-4-large + rerank-3 | **0.990** | 0.990 | **1.000** |

Findings:

- pplx+rerank-3 beats voyage-4-large alone at r@1 (0.960 vs 0.940) — the cheap embedder's recall (0.92@10) is sufficient for rerank-3 to recover nearly everything.
- voyage+rerank-3 is the quality ceiling (0.990/1.000).
- Operating point is a cost/quality frontier: pplx arm ≈ 6× cheaper embeddings, −3pts r@1 vs the voyage+rerank ceiling, +2pts vs voyage alone. Rerank is per-query over top-30; embed cost is per-chunk at index time plus per-query.

### Parallel lanes (proposed)

Stage dependency DAG for a first parallel version of `build.py`. Each lane can run concurrently once its inputs are ready; writers that touch the same nodes stay ordered.

| Lane | What can run and what it waits for |
| --- | --- |
| **Spans and chunks** | Start `spans` immediately. Start `chunks` when `spans` finishes because `CHUNK_OF` and its overlap score use the finished function spans (`chunks.py`). |
| **Local facts** | Start `calls`, `imports`, `params`, and `enrich` as worker slots open. They use the nodes and source or SCIP data, then write their own facts. `structure` later needs the spans, parameter facts, and inheritance edges (`calls.py`, `structure.py`). |
| **External symbols** | Keep `external → external_scip → stubresolve` in order initially. The writers keep their call-edge provenance separate, but they can update the same external nodes and properties. After `stubresolve`, `runtime_sig` and `references` can overlap. `callshape` can also run once both external call writers and `calls` finish (`external.py`, `external_scip.py`, `stubresolve.py`, `callshape.py`). |
| **Context and finish** | Start `context` once chunks, spans, and both kinds of call edges are ready. It can run while `references` and `runtime_sig` run. Then `embed` can overlap `cpg` once `structure` is also done. `arityaudit` can start as soon as call shapes and local, stub, and runtime signature facts are ready. Keep `verify` last for the first comparison (`context.py`, `cpg.py`, `arityaudit.py`). |

Ordering caveat: keep `structure` **after** `references` and `runtime_sig` in the first parallel version. `structure` can create external nodes that those stages match; moving it earlier would let them see symbols the current sequential build never sees during those passes (external reference matching, runtime signature selection).

Expected win is bounded: ~25s of the 64s total is per-stage spawn + driver-connect overhead. Parallel lanes overlap that cost, but only if the driver tolerates concurrent writers — the ordered external-symbols lane is the hazard. A merged in-process runner with a single writer queue is the safer first step.

### Pipeline model (proposed)

Stages as composable functions over an in-memory graph view. The database becomes a persistence boundary, not the working medium.

```

relate (.rl) ──load──▶ GraphView (in proc) ──▶ stage(view, ctx) ──▶ ... ──▶ verify ──▶ flush ──▶ relate

```

- **Stage signature:** `stage(view: GraphView, ctx: Ctx) -> GraphView`. Pure with respect to the graph — returns a new value, never mutates in place, never writes to the DB. `Ctx` carries the effectful services (embed/rerank APIs, LLM clients, pyrefly subprocess, file IO).
- **Lego ports:** each stage declares a manifest — `needs` / `produces` / `writes` — so composition is declarative. The scheduler is a ready-queue over manifests (~40 lines), not a DAG engine; valid orderings fall out of the ports. Optional stages (`audit`, `gds`, treeloom, `trace.py`) drop in by manifest alone.
- **Verify is a function:** `verify: GraphView -> Either[GraphView, Report]` — composes like any stage, stays last naturally via `needs=all`.
- **No state tracking (pyrefly-style):** recompute the whole view each build; no dirty-sets, deltas, or WAL. Correctness comes from immutability, not bookkeeping. Provenance collapses to one stamp per flush: `(stage, manifest_version, input_hash)`. If a stage ever gets slow, memoize on input hash — opt-in, not built-in.
- **Failure = rerun.** Deterministic core is ~30–60s; cheaper than recovery machinery. Per-stage snapshots come free if the view is persistent (structural sharing), but are not required.
- **Single writer.** All mutations serialize through one flusher — the external-symbols write-collision hazard becomes a merge-order question at the view level, not a DB lock problem. This also enables partial flushes: publish lane-complete subgraphs once their `verify` subset passes ("base graph early").
- **Async evidence lanes schedule around this core, not inside it.** The VM worker collects runtime observations into a side store keyed on graph identities; reconciliation is a flusher merge. Readers traverse on `produces` availability — matching the annotation-layer design above.

Open questions: `GraphView` representation (dict-of-dicts vs embedded-relate adapter behind a `session.run` shim — the latter is the smaller first step); mutation-cost discipline at monorepo scale; whether `runtime_sig` stays on the critical path or joins the annotation lane (callshape/arityaudit consume its facts).
