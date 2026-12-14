# Round 1 — role and purpose annotations

**Date:** 2026-12-11
**Iteration:** 1
**Model:** `gpt-5.4-mini`, temperature 0, prompt sha recorded per node in
`reflex_prompt_sha` (16 hex chars of the template).

## Question

Does adding a one-sentence `purpose` (generated from the node's subgraph plus
its source) to chunk context improve retrieval of that code?

## Setup

- 1,206 of 1,209 functions annotated (`reflex_role`, `reflex_purpose`).
- Corpus: this repository; 100 docstring-derived, name-de-leaked questions.
- Chunks: cAST, budget 800, 1,331 chunks.
- Embeddings: `voyage-context-4`, 1024 dimensions.
- Judge: `pplx-decider-v1.3`, pointwise, top-10 pool.
- Context sidecar exported by `export_chunk_context.py`; the bench never reads
  Neo4j.

## Results

| arm | r@5 | MRR |
|---|---|---|
| retrieve, context without purpose | 0.880 [0.810, 0.940] | 0.739 [0.668, 0.802] |
| retrieve, context + purpose | 0.880 [0.810, 0.940] | 0.738 |

| arm | r@5 | MRR |
|---|---|---|
| retrieve + decider, context without purpose | 0.950 [0.900, 0.990] | 0.836 [0.777, 0.890] |
| retrieve + decider, context + purpose | 0.970 [0.930, 1.000] | 0.846 [0.788, 0.895] |

## Verdict

**Neutral for embedding, +2 points at the judge, both inside the noise.**

Accepted: nothing is enabled by default. The annotations remain queryable
properties on the graph (`reflex_role`, `reflex_purpose`) and are available to
callers, but `# Purpose:` does not enter the default context export.

The honest reading is that purpose text is redundant with the source the
embedder already sees, while the judge benefits slightly because it can weigh a
stated intention against the question. +2 points on 100 questions cannot
distinguish that from zero.

## Cost

~1.7M input/output tokens of the 3M daily allowance for `gpt-5.4-mini`; judge
spend $0.005 per arm; embeddings $0.06 per arm.

## What the round established about the loop

- The sidecar export is the right seam: bench → graph is a JSON file, no
  database dependency, and the same questions compare cleanly across arms.
- Annotating a subsystem the questions do not target gates nothing — round 1
  had to annotate the evaluated corpus (`api/`) before the first measurement
  meant anything.
- Judge-stage effects need a paired test; per-arm intervals overlap at n=100.

## Next

1. Paired bootstrap over per-query results before accepting any +2-point claim.
2. Edge audit round, which measures something retrieval cannot: error rate per
   edge kind.
3. If purpose stays neutral, test it only in judge prompts rather than in
   embeddings.

## Paired gate (added after round 2)

`reflex/gate.py` reruns both arms over the same questions and bootstraps the
paired difference (5,000 resamples), because per-arm intervals overlap even when
the paired difference is stable.

| comparison | delta r@5 | 95% CI | p(delta <= 0) |
|---|---|---|---|
| purpose vs plain context | +0.010 | [-0.020, +0.040] | 0.398 |
| context vs no context | +0.030 | [-0.030, +0.090] | 0.198 |

**Neither effect is established at n=100.** The earlier "+2 points at the judge"
was an unpaired observation and does not survive as a claim. The only lever
measured today that clearly moves retrieval is the Decider (0.880 -> 0.950
unpaired), which still needs its own paired gate.

Decision unchanged and now justified: purpose stays a queryable property, out of
the default context.
