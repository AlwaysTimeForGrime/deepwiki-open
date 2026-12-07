# DeepWiki Evaluation Bench — Remaining Work Plan

**Updated:** 2026-11-26  
**Worktree:** `C:\Projects\deepwiki-open\.worktrees\deepwiki-open`  
**Branch:** `work/deepwiki-open`  
**Purpose:** Track only the work still required to complete the reusable DeepWiki evaluation bench and its legacy migration.

## Current completion gate

The current implementation is green, but the plan is not complete. The latest verified baseline is:

- `tests/bench` + `bench/tests`: **115 passed, 17 warnings**.
- Full repository suite: **302 passed, 2 skipped, 75 warnings**.
- `git diff --check`: passed.
- No commit or push has been made.

The items below are the remaining work. Completed package foundations, evaluators, cache readers, provider boundaries, reporting helpers, CLI, and migrated script paths are intentionally omitted from this document.

## 1. Freeze the remaining historical compatibility surface

### Work

- Complete credential/path sanitization review for all historical fixtures and manifests.
- Freeze representative golden artifacts for every still-supported legacy output shape: retrieval summaries and misses; rerank orders and scores; purity and spill/coverage fields; generation/citation/symbol coverage fields; pointwise and packed Decider outputs; operational summaries and cache metadata.
- Record any intentional semantic difference between legacy and package output.
- Add explicit rejection tests for malformed, stale, or ambiguous historical artifacts.

### Done when

- Every remaining legacy entry point has at least one sanitized golden fixture.
- Golden comparisons identify field-level differences rather than only pass/fail status.
- No fixture contains credentials, live API values, machine-specific paths, or repository cache mutations.

## 2. Complete production-compatible source, AST, and chunking adapters

### Work

- Extend the minimal Rust AST adapter to cover the production structural/cAST requirements.
- Add broader syntax and edge-case coverage: nested modules; attributes and documentation; Unicode and replacement-decoded input; multiline and empty items; exact identifier and implementation relationships.
- Implement production splitter and cAST adapters behind the shared chunker interface.
- Preserve exact source spans and deterministic module/file grouping.
- Add vector-alignment validation for corpus chunks and cached embeddings.
- Keep benchmark-only cAST behavior distinct from production behavior when semantics differ.

### Done when

- Production chunking, benchmark chunking, retrieval, and generation use named compatible interfaces.
- Historical chunk fixtures reproduce expected metadata or document an intentional difference.
- No evaluator reconstructs source spans through text search.

## 3. Expand query datasets and auditability

### Work

- Port remaining document/function query extraction from `gen_questions.py` and legacy retrieval flows.
- Add generated, negative, shuffled, and graph-derived dataset types.
- Record rejection reasons, retry counts, uniqueness, balance, source revision, generator model, and prompt version.
- Add dataset versioning and stable serialization for every dataset type.
- Extend leakage audits beyond identifier overlap to generated/negative/shuffled controls.

### Done when

- All supported query-set types load through one validated package boundary.
- Every accepted and rejected query is auditable.
- Dataset digests and provenance participate in cache and run identity.

## 4. Finish cache migration and production provider wiring

### Work

- Migrate all remaining embedding, rerank, contextual-embedding, and Decider cache families through the package artifact boundary.
- Preserve legacy pickle/JSON/JSONL read compatibility or emit precise migration errors.
- Add schema/version validation for provider, model, dimensions, input type, corpus digest, query digest, chunk configuration, prompt version, and run schema.
- Extract production OpenAI, Voyage, contextual Voyage, Perplexity, and decision-provider transports behind injected protocols.
- Centralize session creation, retries, rate limits, response validation, response-order mapping, and usage capture.
- Keep local PPLX loading separate from HTTP transport and optional.
- Replace remaining mutable/global usage accounting with explicit `Usage` results.
- Preserve pointwise and packed Decider resume semantics and idempotent keys.

### Done when

- Offline/cache-only commands cannot import or invoke network-capable providers unless explicitly selected.
- Live mode requires explicit opt-in and passes cost preflight before the first request.
- Provider contract tests use fake sessions and cover malformed responses, retries, response reordering, fail-open behavior, and usage accounting.
- Interrupted Decider runs resume without duplicate logical scores.

## 5. Complete evaluator runners, manifests, and reporting integration

### Work

- Add typed run manifests for every evaluator family.
- Make each runner accept `RunSpec`, perform preflight, load/compute artifacts, and return typed results.
- Integrate machine-readable JSON, JSONL, CSV, and optional catalog outputs with deterministic reporting.
- Add human-readable rendering as a separate layer; core runners must not print directly.
- Represent failures, partial results, cache hits/misses, latency, usage, and estimated cost explicitly.
- Add remaining source-integrity, chunking, reranking, citation-validity, relationship, cost/latency, and reliability runners where only helper-level support exists today.
- Add an end-to-end manifest reproduction test from repository revision, query digest, configuration, and cache identities.

### Done when

- A completed run can be reproduced from its manifest without relying on current working directory state.
- JSON/JSONL/CSV/catalog/human-readable renderers are separate and deterministic.
- Partial and failed runs remain inspectable and do not masquerade as successful runs.

## 6. Finish legacy CLI migration and historical output parity

### Work

- Complete direct migration of every remaining operational evaluation entry point.
- Compare migrated package/script outputs against golden legacy fixtures field by field.
- Preserve command names, important flags, defaults, cache behavior, and explicit live opt-in.
- Update `docs/handoff/method.md` with package commands while retaining reproducible legacy commands.
- Add a migration guide for cache artifacts and historical benchmark comparisons.
- Add `python -m deepwiki_bench` coverage if it is still separate from the installed console entry point.
- Emit deprecation guidance only after parity is established.

### Done when

- Every documented legacy command either works through the migrated package path or emits a precise migration message.
- Selected legacy and package runs produce equivalent results on golden fixtures.
- No historical result is silently relabeled as a new methodology.
- The package remains importable without Torch/Transformers.

## 7. Add the deferred evaluator families

Only after the compatibility and manifest gates above pass, add and validate: lexical retrieval and exact-identifier controls; hybrid retrieval and fusion; negative and contradiction queries; relationship questions from SCIP or another graph ground truth; change-impact paths; cross-file evidence compilation; multi-repository retrieval; stale-claim and versioned-memory checks; and cost/latency/reliability slices beyond the current summaries.

Each new family must define its dataset, ground truth, metrics, controls, cache/run identity, failure semantics, and minimum evidence required for a product conclusion.

## 8. Final release gates

Before calling the remaining work complete:

- Full historical compatibility fixtures and field-level parity comparisons pass.
- Production-compatible source/AST/chunking adapters pass their edge-case suite.
- All supported query datasets are versioned, digestible, and leakage-audited.
- Cache migration, provider contracts, usage accounting, and live cost gates pass offline contract tests.
- Every evaluator produces a reproducible manifest and deterministic artifacts.
- Legacy commands and package commands are documented and parity-tested.
- Default verification remains offline and credential-free.
- Run the focused bench/compatibility suite, full repository suite, editable-install smoke, CLI smoke, and `git diff --check` from the verified worktree.
- Record exact test counts, remaining skips/warnings, changed files, and any intentionally deferred optional dependency.

## Explicitly deferred until the gates above are met

- DuckDB/PyArrow result catalogs unless the manifest/reporting work demonstrates a concrete need.
- Typer/Rich or other CLI/reporting dependencies unless the current stdlib CLI cannot meet the remaining acceptance criteria.
- Optional fusion/tracking/remote-store systems such as `ranx`, MLflow, fsspec, or DVC without a measured requirement.
- Any live API benchmark run in the default test suite.
