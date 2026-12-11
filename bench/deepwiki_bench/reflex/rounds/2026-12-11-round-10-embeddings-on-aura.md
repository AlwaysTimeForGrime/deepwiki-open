# Round 10 — embeddings on Aura, and the end of hybrid

**Date:** 2026-12-11
**Iteration:** 10
**Tool:** `reflex/graphrag.py` (`--embedder genai|voyage`)

## The constraint, settled

`genai.openai.baseurl` is not a permission problem. The GenAI plugin's
configuration page says it plainly:

> Configuration settings — **Not available on Aura**. You can set configuration
> settings for the GenAI plugin via a file called `genai.conf` … Configuration is
> only possible on self-managed instances.

So Voyage inside the plugin is impossible on this instance, and no grant changes
that: `GRANT SET DATABASE SETTING` is not even valid syntax on this version, and
the console role cannot read `SHOW PRIVILEGE`. The plugin reaches OpenAI, Azure
OpenAI, Vertex AI and Bedrock Titan. One of those is the answer.

## The answer

Use the provider the platform ships, in-database:

```cypher
CALL ai.text.embedBatch($texts, 'openai',
  {token: $tok, model: 'text-embedding-3-large', vendorOptions: {dimensions: 1024}})
```

Documents and queries both go through `ai.text.*`. The client-side Voyage
adapter is no longer on the default path — it exists only as `--embedder voyage`
so the two arms can be compared on identical chunks.

## Results on the corrected chunks

1,417 chunks, context rebuilt (defines / uses / siblings / scope), 100
docstring-derived questions, top_k 30, span-overlap hit, both models present at
once (`Chunk.embedding` and `Chunk.embedding_voyage`, two vector indexes):

| embedder | r@1 | r@5 | r@10 |
|---|---|---|---|
| voyage-4-large (client-side) | 0.790 | 0.960 | 0.990 |
| text-embedding-3-large (in-database) | 0.820 | 0.990 | 1.000 |

Paired bootstrap, same questions, same chunks:

| k | delta (voyage − openai) | 95% CI | questions that disagree |
|---|---|---|---|
| 1 | -0.030 | [-0.130, +0.070] | 25 / 100 |
| 5 | -0.030 | [-0.080, +0.010] | 5 / 100 |
| 10 | -0.010 | [-0.030, 0.000] | 1 / 100 |

**The two models are indistinguishable on this corpus.** Zero is inside every
interval; 25 questions flip at rank 1 for a net of three. The first version of
this record claimed the in-database model was "a small gain" — that was a point
estimate read as a result, and the paired test retracts it.

The question set is the limit, not the models: both reach 1.000 at k=10.
Docstring-derived questions are near-verbatim copies of the code they point at,
so any competent code embedder finds them by rank 10 and rank 1 becomes a coin
toss. Separating the models needs questions that are ambiguous by text alone
("which validator rejects a duplicate stage") and a metric that scores the whole
ranking rather than a binary hit.

Decision: **Voyage stays canonical**, on external benchmark evidence, since the
local measurement cannot separate them and costs nothing to keep (one HTTP call
per query). The in-database OpenAI path remains available as `--embedder genai`
and requires re-embedding when used.

## Hybrid is dead

Same 100 questions, both embedders:

| | hybrid r@1 | hybrid r@5 | delta r@1 |
|---|---|---|---|
| voyage-4-large | 0.010 | 0.930 | **-0.810** |
| text-embedding-3-large | 0.010 | 0.950 | **-0.810** |

`0.010` at r@1 means the correct chunk is essentially never first, while r@5
stays at 0.93–0.95. The right answer is in the fused list; something else is
always placed above it.

Full-text alone explains it:

| full-text only | r@1 | r@5 | r@10 |
|---|---|---|---|
| `chunk_text_fts` | 0.000 | 0.000 | **0.020** |

0.02 at k=10 is chance. The index works — a query about configuring the embedder
returns 5 rows with a healthy score (6.24) — but it returns
`api/rag/pipeline.py` and `api/clients/dashscope.py`: prose words match the
inherited fork, not the code they describe. So fusion takes one lexically
plausible, semantically wrong chunk from the full-text arm and puts it on top,
while the vector arm supplies every real hit at k≥2.

Earlier rounds reported hybrid **+0.110 at r@1** (voyage-context-4) and
**-0.580** (openai 3-large). Both were measured on chunks whose context was a
file path. The corrected measurement is unambiguous and consistent across two
embedders: **equal-weight fusion of these two indexes is worse than the dense
arm alone.** The +0.110 was the outlier of a broken index.

## State

- `Chunk.embedding`: `voyage-4-large` @ 1024, all 1,417 chunks,
  `embedding_model = 'voyage/voyage-4-large'`. One vector, one generation.
- The comparison properties are gone: `embedding_voyage` removed,
  `chunk_embeddings_voyage` dropped. Only `chunk_embeddings` remains, ONLINE,
  next to `chunk_text_fts`.
- `graphrag.py` default embedder is `voyage`; `genai` remains for the
  in-database path.
- It now refuses to run when `Chunk.embedding_model` does not match the
  requested embedder. Two generations coexisted during the comparison, and a
  vector index queried with the wrong embedder returns plausible neighbours with
  no error at all — the same class of silent failure as name-matched identity.

## Note on storage

Embeddings on node properties are a storage detail, not a modelling claim: the
graph is the structural artifact and a 1024-d vendor vector is not structure. It
is there because a Neo4j vector index needs a node property. Two generations
side by side was acceptable for one experiment and is not a shape to keep —
model identity belongs in `embedding_model`, not in a property name.

## Next

- If lexical matching is wanted at all, the field is wrong: `chunk_text_fts`
  covers prose `text` plus the synthetic `context`, and neither is a good
  lexical key for code. An identifier-only field, or `SEARCH` over the code
  tokens, is the thing to test — not another fusion weight.
- Vertex `gemini-embedding-001` is the remaining supported model worth trying;
  it accepts `outputDimensionality: 1024` and is plugin-native.
