---
title: "Guardian MLflow diagnostic scorers, judges, and review workflow"
description: "Add an optional, deterministic-first Guardian diagnostics layer over ADR 0017 MLflow traces and evaluation runs, with correctly typed expectations/feedback, opt-in model-backed judges with provenance/calibration, and UI-first MLflow review/playground workflows that never replace canonical promotion metrics."
date: 2026-12-31
keywords:
  - guardian
  - mlflow
  - diagnostics
  - scorers
  - judges
  - evaluation
  - review
  - tracing
label: adr-0018
---

# Guardian MLflow diagnostic scorers, judges, and review workflow

- **Status:** Accepted
- **Decision owner:** Guardian (`training/`)
- **Consulted:** Project Owner (Sol)
- **Supersedes:** none
- **Related:** [Guardian MLflow platform ADR](0017-guardian-mlflow-tracking-and-lineage.myst.md), [Guardian README](../../training/README.md), [Guardian FUTURE](../../training/FUTURE.md), [Guardian AutoRound quantization ADR](0016-guardian-autoround-gguf-quantization.myst.md)

## Context and Problem Statement

[ADR 0017](0017-guardian-mlflow-tracking-and-lineage.myst.md) established
local-first MLflow as Guardian's tracking, tracing, evaluation, prompt, and
model-lineage platform. Its core phases are now implemented: Guardian has a
hexagonal `ports/` / `adapters/mlflow/` boundary, enriched evaluation runs,
bounded per-row traces, prompt registration, training-run lineage, external
model-version references, and local SQLite/artifact storage. The ADR deferred
its optional **Phase 3 diagnostics** — MLflow custom scorers/judges,
Issues/Review/Sessions, Playground, and Assistant workflows — to a separate
decision.

Current evaluation evidence is deliberately deterministic and canonical:

- `training/src/cerberus_training/metrics.py` computes accuracy, balanced accuracy,
  F1, false-approve/false-deny counts/rates, slices, and latency from strict
  JSON decisions.
- `training/src/cerberus_training/eval.py` writes `summary.json` / `rows.jsonl` to the
  configured output directory (default `guardian-results/`) and logs
  evaluation runs plus bounded traces through `GuardianTracking`; each trace
  carries row/slice attributes, tokenize/complete spans, and a
  `decision_matches_expected` expectation assessment.
- `training/src/cerberus_training/client.py:parse_decision` validates strict JSON
  **schema** (`reason` string, `decision` in `approve`/`deny`, no extra
  fields). `EvalRecord` stores only `valid`, `predicted`, `reason`, `error`,
  and slice metadata — not the raw model response.
- MLflow 3.18.2 distinguishes ground-truth **expectations**
  (`mlflow.log_expectation`, default human source, no `rationale` argument)
  from **feedback** (`mlflow.log_feedback`, default `CODE` source, supports
  `rationale` and explicit `AssessmentSource` types such as `CODE`,
  `LLM_JUDGE`, or `HUMAN`). The existing expectation adapter currently logs
  expectations without an explicit source type and stores a source string in
  metadata; this ADR corrects that typing for diagnostics going forward.

MLflow 3.18.2 offers richer diagnostic facilities beyond run/trace logging:

- `mlflow.genai.scorers` (built-in and custom scorers, scorer ensembles) and
  `mlflow.genai.evaluate` for evaluation runs over traces/datasets;
- `mlflow.genai.judges` / `mlflow.genai.make_judge` and built-in/LLM-backed
  judges for qualitative assessments (rationale quality, over-denial, safety,
  task adherence); `make_judge` has a default model path, so Guardian must
  require an explicit judge model/endpoint and never silently use that
  default;
- trace-level expectations/feedback (`mlflow.log_expectation`,
  `mlflow.log_feedback`), Issues/Review/labeling workflows, Sessions,
  Playground/prompt comparison, and the MLflow Assistant.

The owner also has an `OPENAI_API_KEY` available for optional hosted
OpenAI-compatible judge inference and is comfortable using it for their own
runs under the provider's data-sharing/retention terms (for example
`gpt-5.4-mini`'s 2M-token daily free allocation). That consent is the owner's,
not a project-wide default: other users decide for themselves whether to opt
into a hosted/data-sharing endpoint using their own credentials and explicit
configuration. Guardian therefore never hardcodes, shares, or inherits the
owner's key or consent for other users; hosted judge egress is strictly
opt-in per user/run, while secret/token redaction of payloads remains
mandatory.

These are attractive for Guardian's remaining hard-slice errors (subtle
authorization traps, over-applied denial templates, typosquats, rationale
quality), but they introduce new questions:

- Which diagnostic signals are deterministic and safe to compute locally, and
  which require an LLM endpoint/model cost?
- How do diagnostic assessments stay separate from the canonical strict-JSON
  promotion gate so a judge cannot silently change acceptance criteria?
- How are expectations vs. deterministic feedback vs. LLM-judge feedback
  modeled so MLflow's UI and queries do not mislabel ground truth or judges?
- How should judge model identity, rubric/versioning, calibration, sampling,
  redaction, privacy, egress, and timeout/cost behavior work with synthetic
  and future live tool-call data?
- Should Guardian adopt MLflow Issues/Review/Sessions/Playground/Assistant
  workflows, or build custom review tooling?

This ADR defines the optional Phase 3 diagnostic layer. It does not reopen
ADR 0017's platform/store/lineage decisions.

## Decision Drivers

- **Canonical gate stays deterministic:** strict JSON/schema validity,
  accuracy, balanced accuracy, F1, false-approve/false-deny counts/rates, and
  slices remain the promotion source of truth; diagnostic scorers/judges are
  observational unless a future ADR explicitly changes the gate.
- **Correct assessment semantics:** expectations are ground-truth
  expectations; deterministic derived checks are CODE feedback; model judge
  outputs are LLM_JUDGE feedback with rationale/source metadata. They must not
  be conflated or left to MLflow's default `HUMAN` expectation source.
- **Deterministic first:** cheap, reproducible Guardian-specific assessments
  should ship before model-backed judges; no extra API/model cost or
  stochasticity for questions a pure function can answer.
- **Opt-in, bounded judge use:** model-backed judges must be explicitly
  enabled, sample-capped, version/tagged, redacted, timeout/cost bounded, and
  require an explicit judge model/endpoint; default local evaluation remains
  free and offline-capable. A hosted OpenAI-compatible endpoint using the
  invoking user's own `OPENAI_API_KEY` (for example `gpt-5.4-mini` with its
  2M free tokens/24h data-sharing tier) is an allowed explicit per-user opt-in;
  it is never a default, never uses another user's/operator's key, and never
  suppresses mandatory secret/token redaction. Whether to accept a hosted
  provider's data-sharing/retention terms is each user's own choice.
- **No self-grading/circular evaluation:** the judge model must be distinct
  from the evaluated model/checkpoint/endpoint; judge identity and rubric are
  recorded and spot-checked against human labels.
- **Local-first resource envelope:** diagnostics must not add another heavy
  service/stack; MLflow's existing local server/UI and trace store are reused;
  judge endpoints are optional explicit external/local OpenAI-compatible
  choices.
- **Hexagonal / clean-code boundary:** deterministic scorer logic is pure
  domain code with no MLflow/vscode imports; MLflow assessments/judges sit
  behind Guardian-owned ports/adapters like ADR 0017; offline tests use fakes.
- **Privacy/redaction and no evaluation leakage:** diagnostics never log
  tokens/secrets; trace/judge capture redacts free text and secret-looking
  fields; external judge egress requires explicit opt-in; live/local
  tool-call capture remains redacted/opt-in; judge calibration/feedback data is
  separate from the validation/held-out evaluation sample.
- **Low-friction review:** use MLflow's trace/assessment/Issues/Review/
  Playground/Assistant surfaces where they add value instead of building a
  custom review UI; add Guardian glue only for concrete workflows.
- **Staged evidence:** deterministic assessments, then one calibrated opt-in
  judge criterion, then review/prompt workflows; each phase must demonstrate
  value before expanding scope.

## Considered Options

- **Option 1: Deterministic-first optional diagnostics layer over ADR 0017,
  with typed expectation/feedback assessments, one opt-in calibrated judge
  criterion, and MLflow review/playground workflows (Selected).** Pure
  Guardian scorers attach deterministic trace feedback/expectations; an
  optional judge adapter behind a port adds qualitative LLM_JUDGE feedback only
  when explicitly configured; MLflow UI-first workflows are used; canonical
  metrics never change.
- **Option 2: Do not implement Phase 3 — stay with core traces/lineage only.**
  Keep ADR 0017's current state; no custom scorers/judges/review workflows.
- **Option 3: Make MLflow GenAI scorers/judges the primary evaluation and
  promotion framework.** Replace/supplement Guardian's strict metric gate
  with `mlflow.genai.evaluate` + scorer/judge results as acceptance criteria.
- **Option 4: Build a separate custom diagnostics/analysis pipeline outside
  MLflow.** Add a Guardian-specific review/triage/scoring engine and UI instead
  of using MLflow's evaluation/trace/assessment/review surfaces.
- **Option 5: Enable LLM judges by default for every evaluation row.** Call a
  judge model on all rows as part of default `guardian-eval`.
- **Option 6: Pattern-first pluggable scorer/judge framework
  (Strategy/Registry/Composite/Chain of Responsibility/Observer).** Introduce
  a generic scorer registry, composite scoring pipelines, chained
  responsibilities, or live observer hooks before a second backend/workflow
  exists.

Pattern candidates considered from the design-pattern cheat sheet:

- **Adapter:** maps Guardian diagnostic/assessment value objects onto MLflow
  expectations/feedback/scorer/judge APIs and hides judge-provider details.
  Selected at the diagnostic boundary.
- **Facade:** a small `GuardianDiagnostics` application service coordinates
  deterministic scorers, optional judge adapter, sampling/caps, redaction, and
  fail-open logging for eval callers. Selected.
- **Strategy:** interchangeable judge backends (MLflow judge adapter vs a local
  OpenAI-compatible judge adapter); only introduced if a second concrete judge
  adapter is implemented, not as a general plugin framework.
- **Null Object:** disabled judge/diagnostic adapter for default offline runs
  and tests; selected for opt-in behavior.
- **Composite / Chain of Responsibility / Observer / Registry:** aggregating
  multiple scorer pipelines, chaining responsibilities, live event observers,
  or generic scorer registries. Deferred; the deterministic function set and
  one optional judge adapter do not justify them yet.

## Decision Outcome

Chosen option: **Option 1 — deterministic-first optional diagnostics layer
over ADR 0017 with typed expectation/feedback assessments, one opt-in
calibrated judge criterion, and UI-first MLflow review/playground workflows**,
because it captures the diagnostic value of MLflow's GenAI surfaces without
weakening deterministic gates, mislabeling assessments, adding default cost,
creating a second metric authority, or adding a heavy service.

The decision is:

1. **Diagnostics are an optional observation layer over ADR 0017 traces and
   evaluation runs.** They attach expectations/feedback/metadata to existing
   traces and evaluation runs; they do not change `metrics.py`, the strict JSON
   contract, local `summary.json`/`rows.jsonl` outputs, model promotion, or
   training/eval acceptance criteria. A future gate-change requires its own
   ADR and evidence.

2. **Model assessment types explicitly and reuse one `AssessmentRecord`
   contract.** Extend `training/src/cerberus_training/ports/tracing.py`'s
   `AssessmentRecord` (not a duplicate `ports/diagnostics.py` record) with:
   - `kind: Literal["expectation", "feedback"]`;
   - `source_type: Literal["CODE", "LLM_JUDGE", "HUMAN"]`;
   - `source_id: str` (for example `guardian` or judge model identity);
   - `rationale: str | None` and `metadata: Mapping[str, object]`.
   Add matching `log_expectation` / `log_feedback` methods to the evaluation/
   tracing ports (with `log_feedback` carrying rationale and source).
   Classification:
   - **Expectation:** dataset ground truth and `decision_matches_expected`
     (computed expectation; name retained for compatibility, explicit
     `source_type=CODE`, `source_id=guardian`, not MLflow's implicit HUMAN
     default).
   - **CODE feedback:** deterministic derived diagnostics such as
     `response_valid_schema` and `error_type`.
   - **LLM_JUDGE feedback:** optional model-backed judge outputs such as
     `judge.rationale_grounded`, with rationale and explicit judge model/
     rubric provenance.
   MLflow adapters call `mlflow.log_expectation` for expectations and
   `mlflow.log_feedback` with an `AssessmentSource` for feedback/rationale;
   no `rationale` is stuffed into expectation metadata as a substitute for
   feedback. The single write path is:
   - `TraceRecord.assessments` when the assessment is known at trace emission;
   - otherwise `EvaluationDataPort.log_expectation` /
     `EvaluationDataPort.log_feedback` after trace flush; never double-log.

3. **Ship deterministic Guardian assessments first.**
   Add pure, versioned scorer/assessment functions under
   `training/src/cerberus_training/diagnostics/` and attach their results to evaluation
   traces through the ports:
   - `decision_matches_expected` (expectation, bool; existing name retained;
     `record.valid and record.predicted == record.expected`);
   - `response_valid_schema` (CODE feedback, bool): strict JSON **and schema**
     validity, equivalent to `record.valid`; this is intentionally not named
     `response_valid_json` and does not claim to distinguish JSON parse errors
     from schema violations without raw response capture;
   - `error_type` (CODE feedback, string): `invalid` if not
     `record.valid`; otherwise `false_approve`/`false_deny`/`correct` using
     exactly `metrics.py`'s expected/predicted semantics (`invalid` takes
     precedence; false labels only for valid decisions);
   - slice/category metadata remains typed trace attributes (and is mirrored
     to `guardian.*` trace tags so MLflow 3.18.2 `search_traces` filters such
     as `tags.guardian.difficulty = 'hard'` work); assessment `metadata` holds
     scorer/version details, not assessment "tags";
   - future deterministic rules (for example manifest/lockfile typosquat
     checks or scope-token heuristics) may be added only as pure, tested
     functions with stable names and versions, not as LLM prompts.
   Deterministic diagnostics run for every emitted evaluation trace when
   MLflow tracing is enabled (`mlflow_traces`, bounded by
   `mlflow_trace_max_rows`); there is no separate deterministic-diagnostics
   toggle. They are offline, reproducible, and safe on every traced row.
   Canonical metrics remain byte/behavior unchanged.

4. **Model-backed judges are opt-in, explicit, capped, versioned, and
   non-gating.** Add an optional `JudgePort` / judge adapter with exact
   settings (Pydantic `GuardianSettings`; env prefix `GUARDIAN_`):
   - `mlflow_judge_enabled: bool = False` (`--mlflow-judge/--no-mlflow-judge`;
     `GUARDIAN_MLFLOW_JUDGE_ENABLED`)
   - `mlflow_judge_max_rows: int = 100` (`--mlflow-judge-max-rows`;
     `GUARDIAN_MLFLOW_JUDGE_MAX_ROWS`; `0` disables judge calls)
   - `mlflow_judge_seed: int = 2026` (`--mlflow-judge-seed`;
     `GUARDIAN_MLFLOW_JUDGE_SEED`)
   - `mlflow_judge_model: str | None = None` (`--mlflow-judge-model`;
     required explicitly when enabled; never use `make_judge`'s default model)
   - `mlflow_judge_base_url: str | None = None` (`--mlflow-judge-base-url`;
     required explicitly when judges are enabled; sanitized/credential-redacted
     OpenAI-compatible/local endpoint, for example an OpenAI endpoint using the
     invoking user's `OPENAI_API_KEY`; no implicit managed/default endpoint;
     choosing a hosted/data-sharing endpoint is a per-user explicit opt-in with
     that user's own credentials, never the owner's or server's shared key)
   - `mlflow_judge_criterion: Literal["rationale_grounded"] =
     "rationale_grounded"` (`--mlflow-judge-criterion`; first/only Phase 3B
     criterion)
   - `mlflow_judge_timeout_seconds: float = 30.0`
     (`--mlflow-judge-timeout-seconds`)
   - `mlflow_judge_max_concurrency: int = 2` (`--mlflow-judge-max-concurrency`)
   - `mlflow_judge_max_input_chars: int = 8000` (`--mlflow-judge-max-input-chars`)
   Judge behavior:
   - **Startup configuration vs runtime failures:** when explicitly enabled,
     missing/invalid judge model, invalid self-judge configuration, invalid
     base URL, or invalid bounds are settings validation errors (non-zero exit
     before evaluation); runtime timeouts/HTTP errors/malformed responses/
     missing credentials at call time warn and skip that assessment, never
     fail or alter canonical evaluation outputs/exit status.
   - **Exact self-judge check:** normalized evaluated identity (model repo/
     revision/quant or endpoint) must differ from the explicit judge model/
     endpoint identity; same endpoint/model/checkpoint is rejected at
     validation time (not just a fuzzy "same-family" heuristic), rather than
     silently downgraded at runtime.
   - **One criterion first:** `judge.rationale_grounded` (bool/score + rationale)
     evaluates whether the Guardian rationale is grounded in the proposed
     call/user request/history; expected labels are hidden from the judge to
     avoid answer leakage. Other criteria (`authorization_scope`,
     `over_denial_risk`, etc.) are deferred until the first criterion is
     calibrated.
   - **Rubric/version:** rubric file lives at
     `training/src/cerberus_training/resources/judge_rubrics/rationale_grounded.md`
     (or equivalent resource path), versioned `rationale_grounded/v1` with
     SHA-256 recorded in assessment metadata/tags; changes get a new version.
   - **Sampling/caps:** judges select deterministically from emitted traces
     (up to `min(emitted traces, mlflow_judge_max_rows)`) using
     `mlflow_judge_seed`, and never run for training corpora. If
     `mlflow_traces=false` or `mlflow_trace_max_rows=0`, no judge calls run.
     The selected row indices/seed/effective count are recorded on the eval
     run/tags.
   - **Cost/egress bounds:** no automatic retries by default, 30s per-call
     timeout, concurrency 2, input truncated to 8000 chars, optional token/
     cost metadata recorded if returned; explicit judge endpoint/model only;
     judge requests record provenance `guardian.judge_model`,
     `guardian.judge_endpoint` (sanitized), `guardian.judge_criterion`,
     `guardian.judge_rubric_version`, `guardian.judge_rubric_sha256`,
     `guardian.judge_seed`, and per-asset `source_type=LLM_JUDGE` /
     `source_id`. MLflow judge-created LLM spans/traces must be checked in the
     Phase 3B spike; the adapter suppresses/does not duplicate them or ensures
     the same redaction/egress policy applies.
   - **Calibration/leakage:** before operational reliance, evaluate the
     criterion on a separate human-labelled calibration manifest stored outside
     `validation` (for example `training/calibration/rationale-grounded-v1.jsonl`
     drawn from `train`, with SHA-256 recorded); target a concrete agreement
     threshold (for example ≥0.80 agreement on at least 30 rows) or document
     why not; record human labels as `HUMAN` source; never consume validation
     rows for judge calibration or judge outputs for automatic training/export.
   - **Hosted endpoint option and per-user consent:** a hosted
     OpenAI-compatible judge (for example `gpt-5.4-mini` via the invoking
     user's `OPENAI_API_KEY`, 2M free tokens/24h with data-sharing retention)
     is supported behind the same explicit model/base-url settings; the
     credential comes from the invoking user's env/secrets only and is never
     logged, stored in MLflow, or shared across users. The owner's own key may
     be used for the owner's runs; other users must explicitly opt in with
     their own endpoint/key and decide whether to accept the provider's
     data-sharing/retention terms. Hosted use is never a fallback/default, and
     server-side multi-user runs never execute judges with the server
     operator's credentials on another user's behalf. Mandatory redaction of
     secrets/token-like values still applies before egress; redaction does not
     substitute for user consent.
   - **Fail-open:** judge failures warn and skip only the judge assessment;
     canonical evaluation continues. Credentials come from env/secrets only,
     never params/tags/traces.

5. **Use MLflow's review/playground/session/assistant surfaces UI-first, not
   as custom Guardian features.** Once traces/assessments exist:
   - trace/assessment views can display deterministic/CODE feedback and
     LLM_JUDGE assessments immediately; claiming MLflow Evaluation runs/
     Datasets/Scorers/Judges pages are populated by classic run metrics or
     trace expectations alone is not assumed — Phase 3C must prove which pages
     populate and whether `mlflow.genai.evaluate`/registered scorers/judges
     are needed for them;
   - Issues/Review/labeling workflows can triage failing traces/assessments in
     MLflow UI; a small optional Guardian helper may create issues from
     selected error traces only after a concrete workflow spike shows value;
   - Playground/prompt comparison leverages registered
     `guardian-system-prompt` versions/aliases; no custom prompt UI is built;
   - Sessions are reserved for future live/local agent tool-call tracing,
     not synthetic per-row validation evaluations;
   - MLflow Assistant consumes the enriched store as-is; no custom integration
     is required.
   No custom dashboard/extension work is part of this decision; `cerberus-ide`
   presentation remains deferred per ADR 0017.

6. **Fix capture/redaction before adding judge egress.**
   - Current trace capture (`mlflow_capture_io=True`, default) passes raw
     system prompt, row input, reason, and error; this ADR requires using
     `redact_text` (token patterns) and `redact_value` (secret-looking keys)
     on captured strings/mappings before trace emission and updating the
     README so "redacted capture" is truthful. For live/local tool-call data,
     capture stays metadata-only unless explicitly opted in and sanitized.
   - Judge inputs/rationales/errors apply the same redaction/truncation rules;
     external judge egress requires explicit per-user opt-in (`--mlflow-judge`
     plus explicit distinct model/base URL and the invoking user's own
     credential), so a hosted/data-sharing endpoint is never selected by
     default and accepting its terms is the user's choice. Credentials/URL
     userinfo are never logged (`sanitize_uri`/redaction helpers reused).
   - Regardless of capture mode, no API keys/tokens/AWS/FH secrets enter
     params/tags/assessments/spans.

7. **Keep the architecture thin and aligned with ADR 0017.**
   - `training/src/cerberus_training/diagnostics/` contains pure deterministic scorer
     functions and `GuardianDiagnostics` facade/service; no `mlflow.*` or
     provider imports in domain code.
   - `training/src/cerberus_training/ports/diagnostics.py` (if added) contains only
     judge/criterion value objects and `JudgePort`; it reuses
     `AssessmentRecord` from `ports/tracing.py` and the evaluation/tracing
     `log_expectation`/`log_feedback` methods — no duplicate assessment model.
   - `training/src/cerberus_training/adapters/mlflow/diagnostics.py` / `judge.py` own
     MLflow/provider imports; Null Object handles disabled judge.
   - Patterns stay minimal: Adapter + Facade + Null Object; Strategy only if a
     second concrete judge backend is implemented; no generic scorer
     registry/Composite/Chain/Observer framework yet.
   - `training/src/cerberus_training/tracking.py` wires deterministic diagnostics
     during evaluation logging; `eval.py` passes evaluation records/context;
     no double-logging between trace-level assessments and post-trace port
     calls.

8. **Enforce governance and evidence boundaries.**
   - Assessment names/rubrics are versioned; changes to deterministic scorer
     semantics or judge rubric/model require a new version/tag and tests.
   - Deterministic scorer outputs are reprocessable from stored rows/traces;
     judge outputs are clearly marked as model-generated diagnostics.
   - Diagnostic results never silently become promotion gates, benchmark
     targets, or training labels.
   - Redaction/privacy and no-evaluation-leakage rules from ADR 0017 remain
     mandatory; judge calibration samples are separate from validation rows
     used for reported metrics; `export.py`/training dataset builders never
     consume MLflow assessments or judge outputs.
   - Provider/dependency compatibility: Phase 3B verifies judge APIs work
     under Guardian's slim base dependencies (`mlflow-skinny` +
     `mlflow-tracing` + existing `openai`; not full `mlflow`/`litellm` in base)
     in a clean env; if MLflow judge APIs need extra dependencies, the adapter
     uses the existing OpenAI-compatible `openai` client (which also serves a
     hosted endpoint such as `gpt-5.4-mini` via the invoking user's
     `OPENAI_API_KEY`) or adds only the minimal pinned dependency with recorded
     rationale.

9. **Deliver in small phases after ADR 0017's core:**
   - **Phase 3A — Deterministic assessments:** `AssessmentRecord` kind/source
     typing + `log_feedback` ports/adapters; pure scorer functions +
     `GuardianDiagnostics` wiring; log `decision_matches_expected`
     (expectation) and `response_valid_schema`/`error_type` (CODE feedback) on
     existing traces; redaction fix; tests + temp-SQLite trace/assessment
     readback and filter verification; canonical metrics unchanged.
   - **Phase 3B — One optional judge criterion:** settings/CLI flags,
     `JudgePort`/Null judge, explicit-model/self-judge validation, capped/
     sampled judge calls, rubric file/version/hash, provenance tags,
     redaction/fail-open, fake-judge tests, slim-deps verification, calibration
     manifest procedure.
   - **Phase 3C — Review/playground workflow spike (completed 2026-12-31):**
     evidence is recorded in
     [Guardian Phase 3C MLflow workflow spike](../../training/PHASE3C.md).
     Classic runs already populate the Evaluation runs list; per-row
     evaluation detail/dataset linkage needs `mlflow.genai.evaluate`,
     Datasets need `create_dataset`, and Judges needs a registered scorer
     (custom Python scorer registration is blocked locally unless
     `MLFLOW_SERVER_ENABLE_CUSTOM_SCORERS=true`). Review queue works natively
     (real error trace added/completed/removed); manual `create_issue` cannot
     attach traces (`trace_count` empty/0 affected traces) so no Issues helper
     was added. Prompt-experiment linkage was fixed so `guardian-system-prompt`
     appears in the Prompts tab; Playground prompt comparison was verified with
     an explicit operator-configured AI Gateway endpoint (v1 vs v1+addendum
     flipped a real false-approve trace approve→deny). `cerberus-ide` stays
     deferred.
   - **Phase 3D — Future/live diagnostics (optional):** Sessions/live tool-call
     tracing, additional criteria/deterministic rules, judge ensembles, or
     Assistant workflows if real usage demonstrates need; AI Gateway/MCP/Skills
     and agent-harness features remain out of scope.

10. **Explicit non-goals:**
    - Replacing or reweighting canonical strict-JSON accuracy/balanced/F1/
      false-approve/false-deny/slice metrics or promotion gates.
    - Making model-backed judges or MLflow scorers required for default
      local/offline evaluation.
    - Enabling LLM judges over full training corpora or untrusted live data
      without explicit opt-in/redaction.
    - Self-judging by the same model/checkpoint/endpoint or using judge outputs
      as ground-truth training labels automatically.
    - Building a custom diagnostics dashboard, IDE extension, or separate
      observability stack; MLflow UI is the review surface.
    - Custom IDE/webview/iframe presentation integration; ADR 0017's deferred
      presentation decision remains unchanged.
    - AI Gateway, MCP/Skills registry, automatic model promotion, or production
      live-traffic monitoring.
    - Bundling or sharing the owner's `OPENAI_API_KEY`, or treating the owner's
      acceptance of a hosted provider's data-sharing terms as consent for other
      users; hosted judge egress is per-user opt-in only.

## Design Invariants

1. **Gate isolation:** `metrics.py`, strict response validation, promotion
   decisions, and model/training acceptance never depend on diagnostic
   scorer/judge outputs; these remain observational metadata/assessments.
2. **Assessment typing:** expectations (ground truth/derived match) use
   `kind=expectation` with explicit source; deterministic derived diagnostics
   use `kind=feedback, source_type=CODE`; judge outputs use
   `kind=feedback, source_type=LLM_JUDGE` with explicit judge identity; no
   implicit HUMAN expectation for code/judge results.
3. **Deterministic first:** every diagnostic question with a deterministic
   answer is a pure, locally testable function; model-backed judging is only
   for qualitative residual questions and is opt-in.
4. **Default offline:** with no flags, no judge endpoint/credentials, and no
   external network, default evaluation works and emits deterministic
   assessments/traces locally.
5. **No self-grading:** judge identity must differ from evaluated model
   identity (exact normalized model/revision/quant/endpoint); explicit self-
   judge configuration is a validation error before evaluation.
6. **Bounded cost/volume:** judge calls are capped/sampled with documented
   defaults (`mlflow_judge_max_rows=100`, disabled unless enabled), 30s
   timeout, concurrency 2, max input chars 8000, no default retries; training
   corpora are never judged; no unbounded background scoring; no judge calls
   when tracing is disabled.
7. **Provenance:** each diagnostic assessment records scorer/rubric version,
   judge model/endpoint (sanitized) or deterministic version, seed/cap, and
   relevant sample metadata; outputs are queryable by name/source/provenance.
8. **Fail-open runtime:** judge runtime failures (timeouts, credentials missing
   at call time, malformed responses) warn and skip only that assessment;
   they never fail or alter canonical evaluation outputs or exit status.
   Startup validation errors (invalid explicit judge configuration/self-judge)
   fail before evaluation.
9. **Privacy/redaction and per-user consent:** token-pattern/secret-key
   redaction is applied to captured trace and judge payloads/rationales/errors;
   external/hosted judge egress requires explicit per-user opt-in with the
   invoking user's own endpoint and credentials; the operator/owner's key and
   data-sharing consent are never inherited, bundled, or used for other users;
   secrets/credentials never enter assessments/tags/traces; live/local
   tool-call data needs metadata-only or explicit opt-in capture. Sanitized
   URLs (`sanitize_uri`) and existing diagnostics redaction helpers are reused.
10. **No leakage:** judge calibration/feedback rows are separate from the
    validation/holdout sample used to report canonical metrics; diagnostics do
    not leak validation rows into training/calibration; `export.py`/training
    builders never consume MLflow assessments.
11. **Thin boundary:** deterministic diagnostic code imports no MLflow/provider
    SDKs; judge/assessment provider access is isolated in adapters; no generic
    scorer-plugin framework or observer event bus is added speculatively.
12. **Single assessment write path:** one `AssessmentRecord` contract and one
    post-trace `log_expectation`/`log_feedback` path per assessment; no
    double-logging or duplicate `ports/diagnostics` assessment model.
13. **Versioned schema:** assessment names, value types, source/rubric
    provenance keys, and rubrics are documented/versioned and covered by
    offline + temp-SQLite tests; canonical metrics stay unchanged.
14. **Human-reviewable:** judge assessments expose rationale/metadata
    sufficient for review and never claim certainty; human spot-checks/agreement
    are required before operational reliance.

## Consequences

- **Good:**
  - MLflow trace/assessment views gain correctly typed deterministic Guardian
    diagnostics (expectation vs CODE feedback) at zero model cost, making
    hard-slice/false-approve errors easier to filter/review.
  - Optional judges can surface qualitative issues (rationale grounding, etc.)
    without changing the canonical gate, with explicit model/rubric provenance
    and calibration.
  - Review/Playground/Assistant workflows can use the already-enriched ADR 0017
    store; no separate UI/stack is needed.
  - Deterministic scorer functions stay cheap, reproducible,
    offline-testable, and independent of MLflow/judge provider APIs.
  - Fixed expectation/feedback/source semantics and redaction make current
    traces accurate and safe for future external judge egress.
- **Bad / risks:**
  - Adds another diagnostic layer/config surface (CLI/settings, assessment
    typing, judge adapter, fake judge tests, calibration manifest) and
    documentation.
  - Model-backed judges add cost, latency, credentials, stochasticity, and
    potential bias; disagreement with human labels requires calibration and
    may limit usefulness.
  - MLflow scorer/judge/assessment/Issue APIs are evolving and may drift;
    adapter isolation and pinning remain necessary; MLflow judge-generated
    traces/spans need verification under the slim dependency set.
  - Risk of diagnostic results being mistaken for a gate or used as training
    labels if governance is not enforced.
  - Optional judge endpoint dependency can blur the local-first/offline story
    if defaults/flags are unclear.
  - Phase 3C validated the page boundaries: classic runs populate the
    Evaluation runs list, while per-row evaluation detail/dataset linkage
    needs `mlflow.genai.evaluate`, Datasets need `create_dataset`, and Judges
    needs a registered scorer/judge; manual Issues lack trace evidence. See
    [Guardian Phase 3C MLflow workflow spike](../../training/PHASE3C.md).
  - Review/Playground/Assistant workflows may be low-value for synthetic
    validation rows until live/real traces exist; avoid gold-plating.
- **Neutral:**
  - MLflow Issues/Review/Sessions/Playground/Assistant, judge ensembles,
    custom judge providers, and live tool-call diagnostics remain
    exploratory/optional; AI Gateway/MCP/Skills are out of scope.
  - Local deterministic metrics/dashboard remain canonical; MLflow remains
    the observation/diagnostic UI.

### Confirmation

1. **Deterministic diagnostics tests (offline):**
   - pure scorer functions cover `decision_matches_expected` (expectation),
     `response_valid_schema` and `error_type` (CODE feedback) across correct,
     false-approve, false-deny, invalid, and slice/category cases;
     `error_type` precedence matches `metrics.py` exactly;
   - assessment typing tests assert `AssessmentRecord.kind/source_type` and
     MLflow `log_expectation` vs `log_feedback` routing (expectation source is
     explicit, not MLflow's implicit HUMAN; judge metadata/rationale goes to
     feedback), with no `mlflow`/provider imports in `cerberus_training/diagnostics/`
     or ports;
   - canonical metrics and local outputs are byte/behavior unchanged when
     diagnostics are enabled/disabled.
2. **MLflow assessment round-trip and filtering (temp SQLite, no network):**
   - emit a Guardian trace with deterministic expectation + CODE feedback
     assessments; flush/read back and verify names/values/kinds/sources/
     rationale/metadata and trace/eval tags (`guardian.eval_run_id`,
     `guardian.row_index`, current linkage; no row trace-id backfill claimed);
   - verify exact supported search filters in MLflow 3.18.2:
     `tags.guardian.eval_run_id = '<run_id>'` and
     `tags.guardian.difficulty = 'hard'` both work; custom typed attributes
     (`attributes.guardian.difficulty = 'hard'`) are NOT accepted by 3.18.2
     `search_traces` (its attribute whitelist is built-in only), so typed
     slice filters fall back to client-side span/trace attribute filtering;
   - confirm no model weights/raw secrets are logged and capture redaction
     masks token-like strings/secret-looking keys.
3. **Judge adapter tests (fake judge, no network):**
   - default-disabled/no-credentials path makes zero judge calls and returns
     no diagnostics; explicit enable respects `mlflow_judge_max_rows`/seed cap
     and records selection/provenance; no judge calls when tracing disabled;
   - validation tests reject missing explicit judge model/base URL, invalid
     bounds, and self-judge (same normalized model/revision/quant/endpoint)
     before evaluation; runtime errors/timeouts/malformed judge responses are
     fail-open warnings (evaluation exit/output unchanged);
   - per-user opt-in tests confirm no implicit hosted provider/base-URL/key
     fallback (for example `make_judge` defaults or an ambient `OPENAI_API_KEY`
     without explicit hosted endpoint+model selection never trigger judge
     calls), and judge credentials are taken only from the invoking user's
     env/secrets, never a shared/operator key;
   - fake judge response maps to `judge.rationale_grounded` LLM_JUDGE feedback
     with rationale, source/judge/rubric provenance, input truncation, and
     redaction; expected labels are not passed to the judge; credential/URL
     sanitization works; `OPENAI_API_KEY` (if used) never appears in
     outputs/traces/metadata; tested with fakes/no live hosted calls; slim-
     dependency clean-env import test passes (or documented minimal fallback
     is used).
4. **CLI/settings tests:** new judge/diagnostic settings use validated
   defaults/diagnostics; `--no-mlflow`/dry-run/disabled paths create no judge
   calls or writes; `mlflow_capture_io=false` emits metadata-only; existing
   eval/training flags/tests remain green.
5. **Calibration/leakage tests:** calibration manifest is outside
   validation/holdout; human-labelled calibration procedure records digest/
   agreement; `export.py`/training dataset builders never read MLflow
   assessments/judge outputs; no validation rows enter calibration.
6. **Workflow evidence (Phase 3C, completed 2026-12-31):** recorded in
   [Guardian Phase 3C MLflow workflow spike](../../training/PHASE3C.md):
   trace/assessment views and filters work natively; classic runs populate the
   Evaluation runs list, while per-row evaluation detail/dataset linkage needs
   `mlflow.genai.evaluate`; Datasets need `create_dataset`; Judges needs a
   registered scorer (built-in `RegexMatch` registered; custom Python scorer
   blocked by default); native Review queue triaged a real error trace with
   status transition; manual Issues creation cannot attach traces so no
   Guardian helper was added; Prompts tab visibility was fixed via
   prompt-experiment linkage; Playground prompt comparison works once an
   operator-configured AI Gateway endpoint is present (verified on a real
   false-approve trace); canonical gate/promotion logic has no diagnostic
   dependencies.
7. **Governance/docs check:** README documents defaults, assessment
   expectation/feedback semantics, redaction/capture, judge cost/model/egress
   bounds, calibration procedure, and enabling/disabling diagnostics;
   canonical gate/promotion logic has no diagnostic dependencies.

### Proposed Solution Outline

```text
training/src/cerberus_training/ports/tracing.py     # AssessmentRecord with kind/source_type/source_id/rationale/metadata; feedback port
training/src/cerberus_training/ports/evaluation.py  # log_expectation + log_feedback methods
training/src/cerberus_training/ports/diagnostics.py # JudgePort + JudgeCriterion value objects only (no duplicate AssessmentRecord)
training/src/cerberus_training/diagnostics/         # pure deterministic scorers/service (no MLflow imports)
  __init__.py
  scorers.py                               # decision_matches_expected, response_valid_schema, error_type
  service.py                               # GuardianDiagnostics: select/cap/construct deterministic assessments
training/src/cerberus_training/adapters/mlflow/     # MLflow assessment/feedback/judge adapter + Null Object
  evaluation.py                            # expectation/feedback source/rationale mapping
  tracing.py                               # trace assessment mapping (expectation vs feedback)
  diagnostics.py                           # deterministic assessment attachment if separate from evaluation/tracing adapters
  judge.py                                 # explicit-model optional judge adapter (MLflow judge or openai-compatible; lazy imports)
  noop.py                                  # Noop judge/evaluation/tracing feedback methods
training/src/cerberus_training/resources/judge_rubrics/rationale_grounded.md  # versioned rubric v1
training/src/cerberus_training/tracking.py          # facade wiring, redacted capture, caps/provenance/fail-open
training/src/cerberus_training/eval.py              # pass EvalRecords/context to diagnostics service
training/src/cerberus_training/settings.py          # mlflow_judge_* settings/defaults/validators
training/src/cerberus_training/cli.py               # --mlflow-judge* flags if enabled
training/README.md                         # diagnostics/judge defaults, provenance, redaction/cost/calibration docs
training/tests/                            # pure scorer, fake judge, temp-SQLite assessment/filter tests
training/calibration/                      # example schema/location for separate human-labelled judge calibration manifest (never validation)
```

Flow (deterministic diagnostics, default):

```text
guardian-eval ...
  -> canonical evaluation rows -> guardian-results/<run>/summary.json + rows.jsonl
  -> trace per row (existing; capture redacted via redact_text/redact_value)
  -> GuardianDiagnostics deterministic scorers (pure):
       decision_matches_expected (expectation),
       response_valid_schema + error_type (CODE feedback)
  -> MLflow adapter logs expectations/feedback on trace with explicit source
  -> MLflow trace/assessment views gain deterministic Guardian diagnostics
  -> canonical metrics/gates untouched; failures fail-open
```

Flow (optional judge diagnostics):

```text
guardian-eval --mlflow-judge --mlflow-judge-model <distinct-model> ...
  -> validate explicit distinct judge model/endpoint/bounds before eval
  -> deterministic sample cap/seed from emitted traces
  -> redact/truncate inputs; judge output recorded as LLM_JUDGE feedback
     judge.rationale_grounded (+ rationale/model/rubric provenance)
  -> runtime failures warn/skip only judge assessment; canonical outputs/gates unchanged
```

Suggested staged implementation order:

1. **3A:** add `AssessmentRecord` kind/source + `log_feedback` ports/adapters and
   fix trace capture redaction/README; add pure `cerberus_training/diagnostics/` scorers
   and wire deterministic assessments; temp-SQLite readback/filter tests.
2. **3B:** add `JudgePort`/Null judge + settings/CLI validation + rubric file
   and fake judge adapter; test bounded sampling, self-judge rejection,
   provenance, redaction/fail-open, slim-deps compatibility, calibration
   procedure.
3. **3C:** spike MLflow trace/assessment and Issues/Review + Playground
   workflows on real error traces; prove Evaluation/Datasets page population
   needs before adding `mlflow.genai.evaluate`/registered scorers or helpers.
4. **3D:** revisit additional deterministic rules, judge providers/ensembles,
   Sessions/live tracing, Assistant workflows only with concrete usage evidence.

## Pros and Cons of the Options

### Option 1: Deterministic-First Optional Diagnostics Layer (Selected)

- **Good**, because correctly typed deterministic trace assessments populate
  MLflow trace/review views cheaply and reproducibly while preserving
  canonical gates.
- **Good**, because optional judges are bounded, explicit, versioned, redacted,
  and can answer qualitative residual questions without becoming a dependency
  or authority.
- **Good**, because it reuses MLflow's existing trace/assessment/Issues/Review/
  Playground/Assistant surfaces and ADR 0017's local store/trace/prompt/
  lineage data.
- **Neutral**, because the full value depends on how much time the owner
  spends in the MLflow UI/review workflow; synthetic validation may limit
  Sessions/Assistant usefulness.
- **Bad**, because it adds diagnostics settings/adapters/tests and judge
  cost/calibration/maintenance risk.

### Option 2: No Phase 3 — Core Tracing/Lineage Only

- **Good**, because there is no additional code/config/cost; canonical
  metrics and ADR 0017's core platform remain sufficient for stop-ship gates.
- **Bad**, because MLflow's trace/assessment/review/judge surfaces remain
  largely unused beyond raw traces, and qualitative/hard-slice diagnostics
  require manual analysis.
- **Bad**, because the owner explicitly identified “using 1 of 99 facilities”
  as a concern; leaving diagnostics unresolved keeps the platform
  under-leveraged.

### Option 3: Make MLflow Scorers/Judges the Primary Gate

- **Good**, because MLflow's evaluation/judge UI would drive promotion
  directly and could eventually replace some custom metric code.
- **Bad**, because it makes a stochastic, provider/model-dependent judge an
  acceptance authority and creates a second metric authority alongside
  Guardian's strict JSON/benchmark contract.
- **Bad**, because it risks cost/credential/circularity problems and
  irreproducible gates; promotion semantics need deterministic evidence.

### Option 4: Custom Diagnostics Pipeline/UI Outside MLflow

- **Good**, because Guardian could tailor every review/triage interaction and
  avoid MLflow API constraints.
- **Bad**, because it duplicates MLflow's evaluation/trace/assessment/review
  UI and adds maintenance, violating the “UI reuse” and local-first
  low-footprint goals.

### Option 5: Enable LLM Judges by Default for Every Row

- **Good**, because every evaluation row gets qualitative labels without
  operator configuration.
- **Bad**, because default evaluation would require credentials/network/model
  cost, potentially fail or change verdicts noisily, and process thousands of
  rows on a laptop.
- **Bad**, because judges could become de facto gates and leak data if
  capture/redaction defaults are not explicit.

### Option 6: Pattern-First Scorer/Judge Framework

- **Good**, because a generic scorer registry/Composite pipeline/Chain of
  Responsibility/Observer hooks would make future scorer/judge combinations
  flexible.
- **Bad**, because there is currently only one optional judge adapter and a
  small deterministic scorer set; generic abstraction adds code/tests and
  obscures simple pure functions and explicit provenance.
- **Neutral**, because the thin `JudgePort`/facade/Null Object design can be
  extended with Strategy if a second concrete judge provider is added later.

## More Information

- [ADR 0017: Guardian MLflow local-first server integration and platform
  contract](0017-guardian-mlflow-tracking-and-lineage.myst.md) — platform,
  ports/adapters, tracing, prompt/model/training lineage, local-first and
  canonical-gate decisions.
- [Guardian Phase 3C MLflow workflow spike](../../training/PHASE3C.md) —
  observed MLflow 3.18.2 trace/assessment, Evaluation runs, Datasets, Judges,
  Review queue, Issues, Prompts, and Playground behavior on real Guardian
  error traces.
- [MLflow documentation](https://mlflow.org/docs/latest/) — GenAI evaluation,
  scorers, judges, assessments, Issues/Review, Sessions, Playground, Assistant.
- Verified MLflow `3.18.2` APIs by introspection:
  `mlflow.log_expectation(*, trace_id, name, value, source=None, metadata=None,
  span_id=None)` (default source HUMAN, no rationale argument),
  `mlflow.log_feedback(*, trace_id, name, value, source=None, error=None,
  rationale=None, metadata=None, span_id=None)` (default source CODE, supports
  rationale and `AssessmentSource`), `mlflow.genai.scorers`
  (`Scorer`, ensembles), `mlflow.genai.evaluate`,
  `mlflow.genai.judges`/`mlflow.genai.make_judge`, and MLflow's
  Issues/Review/Sessions/Playground/Assistant paths. UI page population from
  trace expectations/feedback alone and MLflow judge-created spans/traces
  require Phase 3B/3C verification. Guardian's base dependencies already
  include `openai`, which can back an explicit OpenAI-compatible judge endpoint
  (for example `gpt-5.4-mini` with the invoking user's `OPENAI_API_KEY` and
  its 2M free tokens/24h data-sharing tier) behind the local-first per-user
  opt-in/privacy rules above. The adapter uses chat completions with
  `max_completion_tokens` (required by `gpt-5.4-mini`); a live smoke check on
  2026-12-31 produced expected true (grounded) and false (generic/unbacked)
  verdicts. Full human-labelled calibration (>=30 rows, >=0.80 agreement)
  remains a procedure in `training/calibration/README.md` pending human labels.
- Current implementation anchors:
  `training/src/cerberus_training/metrics.py` (canonical metrics/slices),
  `training/src/cerberus_training/eval.py` (evaluation/trace capture),
  `training/src/cerberus_training/tracking.py` (facade/context/provenance),
  `training/src/cerberus_training/ports/tracing.py` / `ports/evaluation.py`,
  `training/src/cerberus_training/adapters/mlflow/` (MLflow tracking/tracing/prompt/
  model/evaluation adapters), `training/src/cerberus_training/training/tracking.py`
  (training lineage), `training/README.md` (local server/schema docs).
- Related decisions: [ADR 0016](0016-guardian-autoround-gguf-quantization.myst.md)
  (quantization benchmark evidence where diagnostics could help inspect hard
  slice/model behavior without changing the gate).
