# Ideas to Steal

A product-discovery notebook for DeepWiki Open.

“Steal” means study the user job, interaction pattern, and useful mechanism—not
copy proprietary implementation, branding, or unsupported vendor claims. Each
idea stays hypothetical until it earns a place in the evaluation bench.

## Product thesis

DeepWiki Open should not be another repository chatbot. Its opportunity is to
be a **repository evidence and context compiler**:

> Given a repository state and a task or change, produce the smallest useful,
> coherent, evidence-backed context package for a human or coding agent.

The competitors below are useful because they reveal the jobs people pay to
solve. They are not architectural authorities.

## Zoekt-shaped ideas

Zoekt is a useful reminder that repository intelligence needs a fast,
deterministic lexical substrate. It provides trigram-based code search,
substring and regexp matching, boolean query operators, code-oriented ranking
signals such as symbol matches, and APIs/services for searching many indexed
repositories. See the [Zoekt repository](https://github.com/sourcegraph/zoekt)
for the implementation and operational model.

### 1. Build a lexical retrieval arm, not a semantic-only system

Dense retrieval is good at conceptual similarity, but exact code work depends
on names, literals, operators, paths, regular expressions, and negation. A
Zoekt-like arm could provide:

- trigram or n-gram indexing;
- exact substring and regexp search;
- boolean query composition;
- path, language, repository, and symbol filters;
- match context lines;
- stable result explanations.

The useful idea is not necessarily to embed Zoekt directly. It is to make
lexical retrieval a measured peer of BM25, dense retrieval, structural search,
and the Decider reranker.

**Bench additions**

- exact identifier recall;
- literal/configuration recall;
- regexp-query recall;
- negative-query precision;
- symbol-match ranking quality;
- lexical/dense union recall;
- latency and index-size cost;
- performance across many repositories.

### 2. Separate indexing from serving

Zoekt's indexer, index server, and web/API server suggest a useful operational
boundary for DeepWiki:

```text
repository snapshot
  → deterministic index build
  → query service
  → hybrid retrieval / evidence compiler
```

That makes index construction reproducible and lets interactive agents query a
stable snapshot without rebuilding the repository for every question.

### 3. Use lexical search as an evidence and verification tool

Lexical search should not only compete for rank-1 retrieval. It can verify a
semantic answer:

- Did the cited symbol actually occur?
- Are all call sites represented?
- Does the proposed configuration key exist?
- Is the generated claim contradicted elsewhere?
- Did a migration update every old identifier?

This is especially important for the future Diff Impact Pack and versioned
repository claims.

## Agent-system ideas

These projects move the question from “how do I retrieve code?” to “how do I
make the whole code-understanding or experimentation loop improve?” Their
useful ideas belong around DeepWiki's evidence and evaluation layers, not
inside the core retriever.

### Evo: make the evaluation bench executable

Evo turns a codebase into an autoresearch loop: discover what to measure,
instrument a benchmark, run parallel experiments in isolated worktrees, keep
shared failure traces, and gate candidates before accepting them. Its search
supports branching strategies rather than extending only the current best
line. See the [Evo repository](https://github.com/evo-hq/evo).

**Ideas to steal**

- benchmark discovery as a first-class operation;
- experiment trees rather than a single linear history;
- held-out score floors and regression gates;
- shared failure traces and discarded hypotheses;
- Pareto tracking when one aggregate score hides specialists;
- resource-aware scheduling for exclusive versus parallel experiments.

**DeepWiki translation**

Make the evaluation bench an executable research surface. A retrieval or
context change should produce a run record containing the hypothesis, changed
component, cache identity, metrics, gates, failures, and discarded alternative.
The product should be able to say not just “this ranker won,” but “it won on
these slices and regressed on those slices.”

**Bench additions**

- benchmark-discovery usefulness;
- held-out regression rate;
- recovery from a failed experiment;
- hypothesis-to-measured-result traceability;
- cost and wall-clock efficiency of parallel search;
- Pareto-front quality across recall, grounding, latency, and cost.

### AutoResearchClaw: explicit research state and human control

AutoResearchClaw frames autonomous work as a staged research pipeline with
human-in-the-loop modes, budget guardrails, claim verification, experiment
diagnosis and repair, resumability, and reusable skills. Its repository also
describes branching across hypotheses rather than treating autonomy as one
uninterruptible run. See the [AutoResearchClaw repository](https://github.com/aiming-lab/AutoResearchClaw).

**Ideas to steal**

- explicit stage state rather than opaque agent loops;
- intervention policies: full-auto, gate-only, checkpoint, step-by-step;
- hypothesis review before expensive execution;
- verified registries for claims and experimental artifacts;
- pause/resume/reject/approve as first-class controls;
- budget and timeout limits attached to stages.

**DeepWiki translation**

Represent repository analysis as a resumable evidence pipeline:

```text
question
  → scope
  → evidence plan
  → retrieval
  → synthesis
  → claim verification
  → answer or uncertainty report
```

Each stage should expose its inputs, outputs, confidence, cost, and reason for
continuing. This makes DeepWiki useful to a workflow orchestrator without
turning DeepWiki itself into an uncontrolled autonomous agent.

### PocketFlow Codebase Knowledge: teach the codebase, not just answer it

PocketFlow's codebase-knowledge tutorial crawls a repository, identifies core
abstractions and their interactions, and turns them into beginner-friendly
tutorials with visualizations. It also supports local directories and response
caching. See the [PocketFlow Codebase Knowledge repository](https://github.com/The-Pocket/PocketFlow-Tutorial-Codebase-Knowledge).

**Ideas to steal**

- abstraction-first repository explanations;
- generated learning paths for unfamiliar codebases;
- visualizations tied to the analyzed structure;
- explicit include/exclude and size controls;
- cacheable generation stages;
- a simple local-directory path in addition to hosted repositories.

**DeepWiki translation**

Add a tutorial or onboarding projection as a consumer of the evidence model,
not as the core representation. Generate tutorials from verified claims and
source links. Compare tutorial sections against held-out questions to detect
beautiful explanations that omit the important behavior.

**Bench additions**

- newcomer question-answer performance after reading the tutorial;
- abstraction coverage;
- interaction-edge accuracy;
- source citation validity;
- stale-section detection after a commit;
- generation cost with and without cached intermediate artifacts.

### AutoHarness: repository memory that learns, merges, and prunes

AutoHarness learns skills from real agent sessions, merges same-scenario
lessons instead of accumulating near-duplicates, updates skills in use, and
prunes skills that stop being used. It keeps a per-skill ledger and limits
mutation to skills it authored itself. See the [AutoHarness repository](https://github.com/tigerless-labs/autoharness).

**Ideas to steal**

- lessons distilled from actual work rather than separate data collection;
- duplicate detection and semantic merging;
- usage-based validation;
- lifecycle states: proposed, active, stale, merged, pruned;
- per-artifact provenance and decision ledgers;
- strict ownership boundaries for generated memory.

**DeepWiki translation**

Apply the lifecycle to repository knowledge:

```text
observed fact
  → candidate claim
  → corroborated claim
  → active repository memory
  → stale or contradicted
  → superseded / archived
```

Do not let every generated summary become permanent memory. Merge repeated
claims, preserve their evidence, mark stale claims after relevant commits, and
make pruning explainable.

**Bench additions**

- duplicate-claim merge precision;
- stale-memory detection;
- useful-memory recall on later tasks;
- false-memory injection rate;
- provenance retention after merges;
- whether memory reduces agent exploration without increasing errors.

## The four jobs in the market

| Job | Representative tool | User's underlying problem | DeepWiki interpretation |
|---|---|---|---|
| Find code across a code universe | Sourcegraph | “Where is this behavior implemented, and what else depends on it?” | Exact, semantic, structural, and cross-repository retrieval |
| Review the consequences of a change | Greptile | “This diff is small; what could it break elsewhere?” | Diff-aware impact analysis with evidence and confidence |
| Move work through a repeatable engineering loop | Augment | “Can this task go from scope to implementation to verification without constant coordination?” | Context compilation for external agent workflows |
| Preserve repository understanding | RepoWise | “Why does this system work this way, and what will an agent need to know next time?” | Versioned claims, decisions, ownership, history, and uncertainty |

## Sourcegraph-shaped ideas

### 4. Exact search is a first-class retrieval arm

Semantic retrieval should not replace exact search. Repository analysis needs a
combined system that can answer both:

- “Find every call to this symbol.”
- “Find code that implements this concept even if it uses different names.”

**Candidate implementation**

- lexical search;
- symbol definition/reference search;
- structural or AST predicates;
- dense retrieval;
- reranking;
- evidence-set assembly.

**Bench additions**

- definition recall;
- caller/callee recall;
- exact-string recall;
- semantic recall;
- candidate-set union versus each individual arm;
- agent tool calls needed to reach the answer.

### 5. Cross-file and cross-repository impact paths

A useful answer is often a path, not a chunk:

```text
changed symbol
  → caller
  → adapter
  → configuration
  → test
  → deployment surface
```

**Candidate implementation**

Return a bounded impact path with source locations and edge types. Start
within one repository; support multiple repositories only after the local
model is reliable.

**Bench additions**

- path recall;
- path precision;
- missing-edge rate;
- evidence coverage per hop;
- performance as repository count increases.

### 6. Agent-facing repository access

The repository intelligence layer should be consumable by agents through a
small, stable API or MCP surface. The interface should return evidence and
metadata, not only prose.

**Candidate implementation**

- `search(query, filters)`;
- `get_symbol(id)`;
- `trace_impact(symbol_or_diff)`;
- `compile_context(task, budget)`;
- `explain_claim(claim_id)`.

**Design rule**

The agent should be able to inspect why an item was retrieved and what was
omitted.

## Greptile-shaped ideas

### 7. Diff Impact Pack

Input: a commit, pull request, or working-tree diff.

Output:

- changed files and symbols;
- callers and callees;
- affected tests;
- configuration and deployment surfaces;
- historical decisions near the change;
- likely risks;
- evidence-backed verification steps;
- confidence and unresolved questions.

Example finding:

```text
Finding: API contract risk
Changed: api/routes/foo.py:42
Affected:
  - api/client.py:88
  - tests/api/test_foo.py:31
  - docs/api.md:17
Evidence:
  - caller still passes the old positional shape
  - the success path is tested, but the compatibility path is not
  - prior history shows this field was optional
Confidence: high
Suggested verification: ...
```

**Bench additions**

- finding precision at top 1 and top 3;
- missed-regression rate;
- evidence citation accuracy;
- false-positive findings per change;
- agent fix success after receiving a finding;
- test-selection relevance.

### 8. Local review rules as retrieval constraints

Team rules should not be treated only as a final prompt. They can influence
retrieval and verification:

- retrieve the relevant convention;
- identify files that violate it;
- cite the rule and the code;
- distinguish hard policy from style preference.

**Candidate implementation**

Represent rules as versioned, scoped claims with source and severity. Do not
let an unverified generated rule silently become a gate.

### 9. Feedback from accepted and rejected findings

A review system becomes useful when it learns which findings a team accepts,
ignores, or rejects. This should be evidence for ranking, not an opaque reward
signal.

**Candidate implementation**

Record:

- finding shown;
- finding accepted or dismissed;
- dismissal reason;
- subsequent code/test outcome;
- repository and rule scope.

**Bench additions**

- precision before and after feedback;
- whether improvements transfer across repositories;
- regressions from overfitting to one team's habits.

## Augment-shaped ideas

### 10. Task Context Pack

Input:

```text
Add support for X.
```

Output:

- likely implementation files;
- definitions and callers;
- analogous implementations;
- relevant tests;
- configuration;
- architectural constraints;
- historical decisions;
- unresolved questions;
- suggested verification commands.

This is a better first workflow than generic chat over the entire repository.

### 11. Context budget compiler

An agent should be able to request:

```text
I have 8,000 tokens. Give me the best evidence for this task.
```

The compiler should optimize for:

- relevance;
- coverage;
- source authority;
- dependency proximity;
- redundancy;
- uncertainty;
- token cost.

**Bench additions**

- answer quality at fixed token budgets;
- evidence coverage per token;
- redundant-token ratio;
- omitted-critical-evidence rate;
- cost and latency.

### 12. Verification plan generation

The system should not stop at “these files look relevant.” It should produce a
verification plan:

- tests to run;
- static checks;
- affected interfaces;
- likely failure modes;
- evidence that would falsify the proposed implementation.

**Bench additions**

- selected-test precision;
- selected-test recall;
- command validity;
- regression detection;
- human correction rate.

### 13. Workflow orchestration as a separate layer

Do not make DeepWiki responsible for the full ticket-to-PR lifecycle yet.
Provide the context and evidence substrate that Hermes, Codex, or another
workflow engine can consume.

This preserves a clean boundary:

```text
DeepWiki: understand, retrieve, explain, verify evidence
Workflow: plan, edit, execute, review, retry, deliver
```

## RepoWise-shaped ideas

### 14. Versioned repository claims

Instead of treating generated documentation as truth, represent claims with
provenance:

```text
Claim:
  Authentication requests pass through middleware X before handler Y.

Evidence:
  - source locations
  - call graph edges
  - tests
  - commit history
  - last verified revision

Status:
  verified | contradicted | stale | inferred
```

**Bench additions**

- claim verification accuracy;
- citation completeness;
- stale-claim detection after commits;
- contradiction detection;
- source-versus-documentation conflict handling.

### 15. Repository memory with uncertainty

Useful repository memory includes more than code:

- decisions;
- ownership;
- hotspots;
- known risks;
- generated documentation;
- prior failed approaches;
- unresolved questions;
- evidence age.

The important design constraint is that memory must remain inspectable and
supersedable. A fluent summary is not a verified fact.

### 16. Architecture views generated from evidence

An architecture view should be a projection of repository facts, not a static
illustration generated once.

Possible views:

- request path;
- module dependency map;
- ownership map;
- configuration flow;
- test coverage surface;
- change-risk surface.

Each node and edge should link back to evidence and a repository revision.

## DeepWiki-specific opportunities

### 17. Evidence-set retrieval

Do not return ten independently ranked chunks when the answer needs a coherent
set. Assemble complementary evidence:

```text
definition + caller + test + configuration + historical decision
```

The current local-embedding plus Decider work suggests that candidate-pool
size, second-stage selection, and evidence assembly may matter more than
finding one universally superior dense retriever.

### 18. “What we cannot prove” as a product feature

Every answer should be able to distinguish:

- directly verified;
- supported by multiple sources;
- inferred;
- contradicted;
- stale;
- not found;
- not tested.

This is a stronger trust model than polished prose with citations appended at
the end.

### 19. Benchmark-driven product development

Keep the evaluation bench central. Every major feature should add a measurable
question, not merely a demo:

- Does this improve target retrieval?
- Does it reduce agent exploration?
- Does it produce more coherent evidence sets?
- Does it reduce false-positive review findings?
- Does it improve task completion?
- Does it remain useful under a fixed token or dollar budget?
- Does it degrade gracefully when evidence is missing or stale?

## Suggested priority order

### Build next

1. Task Context Pack.
2. Diff Impact Pack.
3. Evidence-set retrieval and context-budget compilation.
4. Claim/provenance representation.
5. Benchmarks for impact, grounding, evidence coverage, and cost.

### Build later

- cross-repository dependency paths;
- review-rule feedback loops;
- architecture projections;
- ownership and hotspot views;
- workflow adapters for Hermes/Codex;
- agent trajectory evaluation using repository evidence.

### Do not prioritize yet

- a broad wiki UI;
- generic repository chat;
- full autonomous ticket-to-PR execution;
- enterprise administration;
- many integrations;
- a graph database solely because a competitor uses one;
- more embedding models without a new evaluation question;
- generated summaries that are not tied to claims and evidence.

## Source notes

These are starting points for studying the user jobs and product positioning.
Vendor-authored claims are hypotheses to investigate, not independent proof.

- [RepoWise](https://repowise.dev/)
- [Sourcegraph](https://sourcegraph.com/)
- [Greptile](https://www.greptile.com/)
- [Augment Code](https://www.augmentcode.com/)
- [RepoWise: Sourcegraph alternatives comparison](https://repowise.dev/blog/comparisons/sourcegraph-alternatives-2026#summary-table)

## Decision rule

Steal the job, not the surface feature. Implement an idea only when it can be
connected to:

1. a concrete user pain;
2. a repository evidence model;
3. an evaluation question;
4. a measurable cost/latency boundary;
5. a clear failure mode.
