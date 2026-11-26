# Decider reranking — local PPLX versus context-4

**Date:** 2026-11-26
**Status:** validated directional result; not a general equivalence claim.

## Finding

A modest open-weight contextual embedder can approach the retrieval quality of
`voyage-context-4` when paired with a pointwise Perplexity Decider reranker and
a sufficiently large candidate pool.

The local PPLX embedder is not equivalent to context-4 as a dense retriever at
equal candidate depth. Its deficit is primarily in rank placement: it finds
many of the relevant targets by rank 100 even when they are not in the first
50. Decider can then recover the ordering.

## Results

The comparison used the same 100-question `codex-rs` benchmark and the same
strict target metric. Values below are the reported full-run results.

| pipeline | candidate pool | r@5 | r@8 | r@20 | MRR |
|---|---:|---:|---:|---:|---:|
| pplx dense | all | 70.0% | 73.0% | 83.0% | 0.511 |
| pplx + Decider | 50 | 85.0% | 85.0% | 85.0% | 0.803 |
| pplx + Decider | 100 | **94.0%** | **94.0%** | **94.0%** | **0.882** |
| context-4 dense | all | 80.0% | 84.0% | 90.0% | 0.692 |
| context-4 + Decider | 50 | 94.0% | 94.0% | 94.0% | 0.886 |
| context-4 + Decider | 100 | **95.0%** | **96.0%** | **96.0%** | **0.898** |

At pool 50, the embedding gap persists: 85% versus 94% r@5. At pool 100,
the gap is within the reported uncertainty: 94% versus 95% r@5, with the
reported 95% CI for the difference at -3 to +5 points.

Both reranked arms reach their candidate-set ceiling in the reported runs.
The local arm improves by 15 r@5 points at pool 50 and 24 points at pool 100,
with no reported top-5 losses at pool 50.

## Cost and operating constraint

The reported total spend for the experiment was $0.195, with zero errors. The
incremental cost for extending the reused top-50 pairs to top-100 was $0.097.
The limiting factor is therefore not API cost but approximately 100 pointwise
requests per query and the resulting latency at the organization rate limit.

This is well suited to batch and offline evaluation. Interactive use likely
needs a smaller pool, more concurrency, batching if supported, or an additional
cheap filtering stage.

## Interpretation

The defensible claim is:

> Local PPLX plus Decider is operationally comparable to context-4 plus Decider
> on this benchmark when given twice the candidate pool.

Do not claim that local PPLX is equivalent to context-4 in dense retrieval, or
that the systems are generally equivalent. The experiment covers one repository,
100 questions, one strict target definition, and one reranking setup. “No
detectable difference” is not proof of equivalence.

## Reusable systems lesson

Evaluate the complete retrieval pipeline rather than the embedder in isolation.
Candidate recall plus inexpensive pointwise judging can matter more than dense
rank quality, especially when open-weight local embeddings make a larger
candidate pool cheap enough to search.

## Next validation

Repeat across additional repositories, query sets, and task types. Preserve the
same paired questions and candidate-pool controls, and report actual token
usage, latency, error rate, and retained-target rate alongside retrieval metrics.
