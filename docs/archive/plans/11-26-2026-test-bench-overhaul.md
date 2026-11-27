1. Source and corpus handling

Shared across retrieval, generation, chunk inspection, and question generation:

• file discovery and deterministic sampling;
• Rust parsing and symbol extraction;
• module/file membership;
• line-span and citation handling;
• chunk construction and grouping.

Current problem: these live mostly in eval_retrieval.py, eval_generation.py, and chunk_lab.py, withslightly different semantics.

2. Typed evaluation data

The scripts pass nested dictionaries with inconsistent keys:

  ─ text
  file
  start
  end
  doc_start
  text

These should become explicit models:

  ─ python
  SourceFile
  CodeSpan
  Chunk
  Query
  QueryTarget
  Corpus
  RankedResult
  MetricResult
  RunSpec
  ArtifactRef

Line spans, path identity, chunk variant, budget units, and source revision should be first-classdata—not incidental dictionary fields.

3. Providers

The scripts currently implement overlapping provider behavior for:

• OpenAI embeddings;
• Voyage embeddings;
• Voyage contextual embeddings;
• Voyage reranking;
• Perplexity pointwise decisions;
• Perplexity packed decisions;
• local PPLX embeddings.

Retry, rate limiting, token accounting, response validation, and usage reporting are repeated andinconsistent.
These need provider protocols, for example:

  ─ python
  class EmbeddingProvider(Protocol):
      def embed_documents(...) -> EmbeddingResult: ...
      def embed_queries(...) -> EmbeddingResult: ...
  class Reranker(Protocol):
      def rank(...) -> RankingResult: ...
  class DecisionProvider(Protocol):
      def score_pairs(...) -> DecisionResult: ...
      def score_groups(...) -> DecisionResult: ...

4. Cache and artifacts

Caching is currently the most dangerous shared concern.
There are separate conventions for:

• embedding arrays;
• grouped contextual embeddings;
• reranker JSON;
• pointwise Decider scores;
• packed Decider scores;
• generated outputs.

Some cache loaders use glob matching or hardcoded paths and do not fully validate provider, model,dimensions, corpus, prompt version, or query set.
A proper package needs one artifact layer:

  ─ python
  ArtifactStore
  CacheKey
  RunManifest
  ArtifactMetadata

Every artifact should identify:

• repository revision;
• corpus/query-set digest;
• chunker and budget;
• provider/model;
• embedding dimensions and input type;
• reranker or judge prompt version;
• package/schema version.

Existing caches must remain readable during migration, but new results should use versioned metadataand safer validation.

5. Ranking and metrics

The same concepts are implemented multiple times:

• strict hit;
• first-line hit;
• unit hit;
• recall@k;
• MRR;
• rank ordering;
• reranker candidate ceilings;
• purity;
• coverage;
• citation validity;
• symbol coverage;
• bootstrap intervals;
• packed-vs-pointwise comparison.

These should be canonical package functions. Otherwise two scripts can report different answers forthe same cached run.

6. Run orchestration and reporting

The current main() functions mix:

• argument parsing;
• corpus building;
• API calls;
• cache reads/writes;
• cost checks;
• metric calculation;
• console output;
• JSON persistence.

The package core should return typed results. CLI code should only:

1. parse arguments;
2. build a RunSpec;
3. call a runner;
4. render JSON, CSV, or human output.

Recommended package shape

I would keep this separate from the production API package:

  ─ text
  bench/
    pyproject.toml
    deepwiki_bench/
      __init__.py
      models.py
      config.py
      source.py
      ast.py
      corpus.py
      chunking.py
      queries.py
      embeddings/
        base.py
        openai.py
        voyage.py
        local_pplx.py
      reranking/
        base.py
        voyage.py
        perplexity.py
      cache.py
      cost.py
      ranking.py
      metrics.py
      generation.py
      reporting.py
      runs.py
      cli.py
      evaluators/
        chunking.py
        retrieval.py
        reranking.py
        purity.py
        generation.py
        relationships.py
        citations.py
        cost_latency.py
    tests/
      unit/
      contract/
      fixtures/
      regression/
      integration/

The current scripts remain as compatibility wrappers:

  ─ text
  scripts/eval_retrieval.py
  scripts/eval_rerank.py
  scripts/eval_purity.py
  scripts/eval_generation.py
  ...

They would eventually become thin calls into:

  ─ bash
  python -m deepwiki_bench retrieval ...
  python -m deepwiki_bench rerank ...
  python -m deepwiki_bench generation ...
  python -m deepwiki_bench relationships ...
  python -m deepwiki_bench compare ...

serve_pplx.py should be treated separately from the core package. Its model loading, CUDA setup, andFastAPI transport are operational infrastructure and should be optional provider/server extras—notimported by normal offline evaluation.

Test families the design should support

This is where your broader point matters. The bench should support more than one retrieval metric.

Repository and source integrity

• file discovery;
• language detection;
• ignored/generated/vendor file handling;
• Unicode and non-UTF8 source;
• exact line spans;
• citation validity;
• source revision identity.

Chunking

• AST versus word boundaries;
• comments and attributes preserved;
• chunk budget semantics;
• overlap behavior;
• duplicate coverage;
• Unicode correctness;
• module membership.

Retrieval

• exact identifier recall;
• lexical/BM25 recall;
• semantic recall;
• structural retrieval;
• hybrid union recall;
• negative queries;
• shuffled-ground-truth controls;
• multi-repository scaling.

Reranking and judging

• candidate ceilings;
• tie-breaking;
• pointwise versus packed ranking;
• fail-open behavior;
• prompt/version identity;
• score-cache resume behavior.

Generation and grounding

• citation validity;
• symbol coverage;
• missing-context versus bad-synthesis classification;
• stale or contradictory claims;
• page scope;
• judge agreement and ties.

Relationship-aware intelligence

• callers;
• implementors;
• dependencies;
• set recall and set precision;
• relation completeness;
• change-impact paths;
• cross-file evidence coverage.

Operational properties

• latency;
• token usage;
• cache hit rate;
• cost preflight;
• actual versus estimated usage;
• retry behavior;
• rate limiting;
• failure recovery;
• reproducibility across runs.

Migration order

I would do this in stages:

1. Freeze current behavior
  • capture current result fixtures;
  • record cache/schema assumptions;
  • preserve the documented benchmark numbers.
2. Extract source, models, chunking, and metrics
  • no provider changes yet;
  • add parity tests against current scripts.
3. Extract cache/artifact handling
  • version keys;
  • validate metadata;
• preserve legacy reads;
• keep offline defaults.
4. Extract provider adapters
• shared retry/rate-limit/usage contracts;
• add missing cost guards to reranking;
• eliminate mutable global usage state.
5. Add typed runners
• retrieval;
• reranking;
• purity;
• generation;
• Decider;
• relationship evaluation.
6. Convert scripts into compatibility CLIs
7. Add new test families
• lexical retrieval;
• relationship ground truth;
• change impact;
• evidence compilation;
• regression slices.

The main rule should be: do not generalize away the current Rust benchmark assumptions until theyare explicitly represented as a Rust adapter and a versioned benchmark profile. Generality shouldcome from interfaces and evaluator contracts, not from pretending every codebase has the sameparsing or query semantics.
This is a proper project objective:

│ Establish a reusable, evidence-producing evaluation framework for codebase intelligence, withtyped data models, provider adapters, validated artifacts, reproducible runs, and extensibleevaluator families.

The worktree is ready for the analysis and migration:
C:\Projects\deepwiki-open\.worktrees\deepwiki-open


# Third party libs that will make life easier for implementation
I searched PyPI and the official project documentation with the current bench architecture in mind.The useful takeaway is not “add an experiment framework and rebuild everything around it.” It is toreuse focused libraries at the seams where the current scripts are duplicating behavior.

Recommended adoption set
1. ir-measures — standard IR metrics

Use this for standard retrieval metrics:

• precision/recall;
• AP/MAP;
• nDCG;
• reciprocal rank/MRR;
• per-query and aggregate evaluation;
• qrels/run interchange.

It already has a qrels/run model close to what the bench needs for standard retrieval comparisons.(pypi.org)
Use it for:

  ─ text
  retrieval recall
  precision
  MRR
  nDCG
  graded relevance
  per-query metric output

Do not force it to handle:

• citation validity;
• source-line overlap;
• chunk purity;
• symbol coverage;
• missing-context versus bad-synthesis;
• relationship completeness.

Those are DeepWiki-specific metrics and should remain ours.
Recommendation: adopt as the standard-metric backend.

────────────────────────────────────

2. ranx — ranking comparison and fusion

ranx is useful for:

• comparing multiple runs;
• rank fusion;
• normalization;
• statistical tests;
• exporting comparison tables.

That maps well to future comparisons such as:

  ─ text
  BM25
  dense
  AST
  dense + lexical
  dense + reranker
  packed Decider
  pointwise Decider

It is especially relevant once we have multiple ranked runs and want to compare or fuse them withoutwriting custom ranking-comparison code. (pypi.org)
Recommendation: optional evaluation extra, not a core dependency on day one.

────────────────────────────────────

3. Hydra + OmegaConf — experiment configuration and sweeps

The current scripts repeat dozens of CLI options:

  ─ text
  repo
  stride
  budget
  chunker
  provider
  model
  dimensions
  top-k
  reranker
  query set
  cache mode
  live mode
  cost ceiling

Hydra is designed for composed configurations and multi-runs. Its multirun/sweeper support mapsdirectly to benchmark matrices such as:

  ─ text
  chunker = word, cast
  budget = 600, 1000, 1400
  embedder = openai, voyage, local-pplx
  reranker = none, rerank-3-lite

Hydra can launch those combinations locally and record each generated configuration. (hydra.cc)
OmegaConf provides the hierarchical configuration layer independently: YAML, dataclasses, and CLIoverrides can be merged through one API. (pypi.org)
Recommendation:

• use OmegaConf or Pydantic models for library-level configuration;
• use Hydra at the CLI/sweep layer;
• do not make every library function depend on Hydra globals.

I would not use Hydra as the internal domain model. It should compose a RunSpec, not become theRunSpec.

────────────────────────────────────

4. diskcache — local cache/artifact coordination

The current scripts have a cache problem, not merely a serialization problem:

• multiple cache naming schemes;
• glob-based discovery;
• inconsistent metadata validation;
• concurrent Decider writes;
• resume behavior;
• hard-coded cache roots.

DiskCache provides persistent disk-backed caches with SQLite/filesystem storage, thread/processsafety, tagging, eviction policies, locking, and throttling helpers. (pypi.org)
It could replace the low-level key/value and locking mechanics, while we retain our own typed cacheidentity:

  ─ python
  CacheKey(
      repository_revision=...,
      corpus_digest=...,
      query_set_digest=...,
      provider=...,
      model=...,
      chunker=...,
      budget=...,
      prompt_version=...,
  )

Recommendation: use DiskCache underneath ArtifactStore; do not let it define benchmark semantics.

────────────────────────────────────

5. tenacity — retry policy

The scripts currently duplicate retry and backoff behavior for:

• OpenAI;
• Voyage embeddings;
• Voyage reranking;
• Perplexity Decider calls.

Tenacity is a mature general-purpose retry library with configurable retry conditions and backoffbehavior. (pypi.org)
Recommendation: use Tenacity for retry policy, but keep these separate:

  ─ text
  retry policy
  rate limiting
  token-per-minute pacing
  cost accounting
  offline/live permission

Tenacity should not become the rate limiter or the cache policy.

────────────────────────────────────

6. DuckDB + PyArrow — result catalog and analytical storage

The bench will eventually produce:

• one row per query;
• one row per ranked result;
• one row per metric;
• one row per run;
• token/cost/latency data;
• comparison matrices;
• failure records;
• provenance metadata.

DuckDB is a local, in-process analytical database that can read and write CSV, Parquet, and JSONwithout requiring a service. (pypi.org)
PyArrow provides the Python interface to Arrow and the Parquet ecosystem. (pypi.org)
This is a better fit than putting every result into nested JSON files forever.
Recommendation:

• Parquet for tabular run/query/result artifacts;
• DuckDB for querying and comparing runs;
• JSON only for small manifests, configs, and human-facing summaries.

Example:

  ─ text
  runs/
    run.json
    config.json
    queries.parquet
    ranked_results.parquet
    metrics.parquet
    artifacts/

────────────────────────────────────

7. Pydantic / pydantic-settings — typed configs and result boundaries

The repository already uses Pydantic in the API. pydantic-settings provides typed settingsmanagement for environment/config inputs. (pypi.org)
Use Pydantic for:

• RunSpec;
• provider settings;
• cost policy;
• cache metadata;
• serialized manifests;
• result summaries;
• validation at CLI/API boundaries.

I would not add another schema system unless there is a measured reason. msgspec is attractive forhigh-performance serialization and validation, but it would create a second modeling style. Itsupports JSON, MessagePack, YAML, TOML, and typed structs, but we do not currently have aserialization bottleneck that justifies introducing it. (pypi.org)
Recommendation: start with Pydantic because it is already in the project. Revisit msgspec only ifresult-catalog throughput becomes measurable.

────────────────────────────────────

8. Typer + Rich — package CLI and reports

Typer would give us a typed command tree without repeating argparse declarations across everyscript. It supports nested commands, automatic help, shell completion, and type-hint-driven options.(pypi.org)
Rich is suitable for:

• progress;
• tables;
• structured summaries;
• metric comparison views;
• cost/preflight reports;
• readable failure output. (pypi.org)

Target CLI:

  ─ bash
  deepwiki-bench corpus ...
  deepwiki-bench chunks ...
  deepwiki-bench questions ...
  deepwiki-bench retrieve ...
  deepwiki-bench rerank ...
  deepwiki-bench generate ...
  deepwiki-bench compare ...
  deepwiki-bench run ...
  deepwiki-bench inspect ...

Recommendation: adopt both for the package CLI, while retaining compatibility wrappers underscripts/.

────────────────────────────────────

9. pytest-benchmark — micro/performance benchmarks

pytest-benchmark integrates with pytest and measures callable performance with calibrated rounds.(pypi.org)
It is appropriate for:

• chunking throughput;
• AST parsing;
• cache serialization;
• ranking;
• metric computation;
• local PPLX inference wrappers;
• result loading.

It is not the right primary system for networked retrieval experiments. Those need the bench’s ownrun/provenance/cost model.
Recommendation: use it for performance subtests, not for end-to-end experiment tracking.

────────────────────────────────────

Useful but defer
MLflow

MLflow provides run tracking for parameters, metrics, code versions, artifacts, datasets, localstorage, and a comparison UI. (mlflow.org)
It could be useful later, but I would not make it the foundation now:

• it is much larger than the current problem;
• it introduces a second experiment database/UI;
• our first need is a trustworthy local run schema and cache/artifact model;
• MLflow would not replace DeepWiki-specific metrics or cache identity.

Recommendation: design our RunManifest and result schema so MLflow can become an optional exporterlater.

DVC

DVC is relevant if benchmark corpora, datasets, or large artifacts need Git-like versioning outsideGit. (pypi.org)
It is probably premature for the current local cached benchmark. First establish:

  ─ text
  repository revision
  query-set digest
  corpus digest
  run manifest
  artifact references

Then decide whether DVC adds value.

fsspec

Useful if artifacts eventually move between local disk, S3, Azure Blob, or other filesystems.(pypi.org)
Do not add it until the bench actually has a remote-artifact requirement. Local Path plusDuckDB/Parquet is simpler initially.

joblib

Useful for NumPy persistence and local parallel execution, but the existing project already usesdirect NumPy/pickle and concurrent.futures. It does not solve the core typed artifact/provenanceproblem. (pypi.org)

────────────────────────────────────

What I would not adopt

• Sacred: its experiment-observer model overlaps with what we need, but it is old and would createanother experiment abstraction to work around. Its PyPI release is from 2024. (pypi.org)
• A full ML workflow orchestrator: Prefect, Dagster, Airflow, or similar would be excessive for thefirst bench version.
• A second schema layer: do not combine Pydantic, dataclasses, Hydra structured configs, and msgspecindiscriminately.
• A second cache framework plus MLflow artifacts plus DVC: that would recreate the infrastructuresprawl we are trying to remove.

Proposed dependency strategy
Core package

  ─ text
  pydantic
  pydantic-settings
  numpy
  scipy
  tiktoken
  tree-sitter

Bench functionality

  ─ text
  ir-measures
  diskcache
  tenacity
  duckdb
  pyarrow

CLI and local usability

  ─ text
  typer
  rich

Optional extras

  ─ text
  [retrieval]
  ranx
  [sweeps]
  hydra-core
  omegaconf
  [performance]
  pytest-benchmark
  [remote-artifacts]
  fsspec
  [tracking]
mlflow
[local-pplx]
torch
transformers
fastapi
uvicorn

My recommendation

Adopt these first:

1. Pydantic / pydantic-settings
2. Typer
3. Tenacity
4. DiskCache
5. ir-measures
6. DuckDB + PyArrow
7. Rich
8. pytest-benchmark

Evaluate but do not immediately adopt:

1. Hydra/OmegaConf for sweep composition;
2. ranx for run comparison and fusion;
3. MLflow as an optional exporter/UI;
4. DVC if benchmark datasets outgrow Git;
5. fsspec if artifact storage becomes remote.

The key design principle is:

│ Reuse libraries for mechanics; keep DeepWiki-owned code for benchmark semantics, evidenceprovenance, code spans, citation grounding, and codebase-intelligence-specific evaluators.

That avoids NIH syndrome.
