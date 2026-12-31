# Guardian Phase 3C MLflow workflow spike

Date: 2026-12-31

This is the concrete Phase 3C evidence required by
[ADR 0018](../docs/ADR/0018-guardian-mlflow-diagnostics.myst.md): which MLflow
3.18 surfaces already populate from ADR 0017/0018 data, which need explicit
GenAI calls, and whether a Guardian helper is justified.

## Environment

- Live server inspected in the browser (headless Edge via Playwright) and via
  its REST/MLflow client API: `http://127.0.0.1:5000`
- UI `3.18.0`; `mlflow` client/server `3.18.2`; server-info:
  `store_type=SqlStore`, `features_enabled.gateway=true`,
  `scheduled_issue_detection=false`
- `guardian-eval` experiment (id `1`): 11 evaluation runs, 1,791 traces shown
  in the Traces tab (1,600 trace IDs linked to runs via
  `guardian.eval_run_id`), 1 registered prompt (`guardian-system-prompt`
  version 1, alias `current`), 0 datasets, 0 registered scorers, 0 issues
- AI Gateway endpoints and secrets lists were empty; no llama-server on
  `:8080`; no LLM-judge feedback in the store

## Findings by surface

### Traces and assessments (works natively)

- `/#/experiments/1/traces` lists the existing traces and the trace detail
  view shows inputs/outputs plus trace assessments.
- The latest 250K run (`6f278de1…`, 500 traces) shows correctly typed
  assessments: `decision_matches_expected` (Expectation, source `CODE` /
  `guardian`), `response_valid_schema` and `error_type` (Feedback, source
  `CODE` / `guardian`).
- Verified trace filters:
  - `tags.guardian.eval_run_id = '<run_id>'` → 500 for the latest run
  - `tags.guardian.difficulty = 'hard'` → hard slice traces
  - `feedback.error_type = 'false_approve'` → only false-approve traces
  - (MLflow 3.18.2 does not accept `attributes.guardian.difficulty`; typed
    attributes are inspected client-side while mirrored `guardian.*` tags are
    server-filterable.)
- No new Guardian UI/helper is needed for trace/assessment review.

### Evaluation runs (list already populates; detail needs GenAI evaluate)

- `/#/experiments/1/evaluation-runs` already lists all 11 classic Guardian
  runs, with the accuracy/balanced-accuracy/F1/false-approve/invalid chart
  and the run-name/type/dataset/n columns. No `mlflow.runType` tag is required
  for this list.
- A dedicated spike experiment `guardian-phase3c-spike` (id `2`) ran
  `mlflow.genai.evaluate` on 4 real `false_approve` rows extracted from the
  latest run (using the trace inputs/outputs/expectations):
  - `nimble-crab-293` (`b390c600…`): metric
    `guardian_schema_valid/mean = 1.0`, 4 traces, scorers list
    `guardian_schema_valid`, dataset shown as `Unnamed dataset` (plain row
    input)
  - `abundant-newt-483` (`108b749c…`): evaluated the created dataset
    `guardian-phase3c-errors-v1`; run detail shows the named dataset, dataset
    digest, `dataset source type=mlflow_evaluation_dataset`, 4 traces, and
    `Scorers (1) guardian_schema_valid`
- `mlflow.genai.evaluate` sets `mlflow.runType=genai_evaluate` and creates
  the per-row test-case/scorer evaluation detail view. Existing classic runs
  did **not** have `mlflow.runType`, yet still populated the Evaluation runs
  list. Use `mlflow.genai.evaluate` only when evaluation-run detail/per-row
  test cases or managed-dataset linkage is wanted; canonical Guardian metrics
  do not depend on it.

### Datasets (empty until explicitly created)

- The Datasets tab was empty for the classic runs and traces.
- `mlflow.genai.datasets.create_dataset(name="guardian-phase3c-errors-v1",
  experiment_id="2", tags=...)` + `merge_records(rows)` populated the Datasets
  page with `guardian-phase3c-errors-v1` (4 records from real error rows).
- Trace expectations/classic runs alone do not create a Datasets entry.

### Judges / scorers (empty until registration; custom code is gated)

- The Judges tab showed the empty state until a scorer was registered.
- Registering a custom Python `@scorer` on this local server failed by
  default with `INVALID_PARAMETER_VALUE`: custom scorer registration is
  disabled outside Databricks unless `MLFLOW_SERVER_ENABLE_CUSTOM_SCORERS=true`
  (arbitrary-code deserialization protection); the error recommends built-in
  scorers or `make_judge()`.
- Registering a built-in deterministic `RegexMatch` scorer
  (`guardian_decision_regex`) succeeded and populated the Judges page
  (`Version 1`, `Evaluating traces: OFF`). The UI groups registered scorers
  under its "LLM-as-a-judge" framing even for this regex scorer.
- Trace-level CODE/LLM_JUDGE assessments do not need scorer registration;
  registered scorers/judges are only needed for the Judges page and automatic
  trace evaluation. Guardian's deterministic diagnostics stay trace
  assessments.

### Review queue (works natively; no Guardian helper needed)

- Review page creates/uses the default user queue
  (`POST /ajax-api/3.0/mlflow/review-queues/get-or-create-user`) and ships a
  default `Feedback` label schema.
- Added a real `false_approve` trace (`tr-ae4efb5f…`) to the default queue via
  `/ajax-api/3.0/mlflow/review-queues/items/add` (`item_type=TRACE`). The
  Review page then showed `Default` with `All (1)` / `Needs review (1)`, the
  trace request/response previews, and `Start review`.
- `set-status` to `COMPLETE` succeeded via the API; the test item was then
  removed, leaving the default queue at 0 items.
- Conclusion: native Review queue + trace assessments cover manual triage;
  no Guardian helper is needed.

### Issues (manual creation works, but cannot attach traces)

- The Issues page was empty.
- `mlflow.genai.create_issue(...)` with `source_run_id`, severity/category,
  description, and trace IDs in `metadata` created an issue and the Issues
  page displayed it (`High`, `Safety`).
- However `Issue.trace_count` was `None` and the UI reported `0 traces` /
  "No affected traces are recorded for this issue": the public `create_issue`
  API takes no trace IDs, and Issues/Evidence are designed around issue
  detection runs (`scheduled_issue_detection=false`; UI offers AI
  "Detect Issues in Your Traces").
- Conclusion: do **not** add a Guardian helper that merely calls
  `create_issue`; it produces metadata-only issues without trace evidence.
  Use the native Review queue and assessment filters; revisit Issues if
  opt-in issue detection is later adopted.

### Prompts and Playground

- Found and fixed a real visibility gap: `guardian-system-prompt` was
  registered in the Default experiment (`_mlflow_experiment_ids: ',0,'`) because
  MLflow's `register_prompt` links to the fluent active experiment, not the
  Guardian experiment. The experiment-scoped Prompts tab filters with
  `_mlflow_experiment_ids ILIKE '%,1,%'`, so it showed "Create your first
  prompt" despite run tags recording `guardian.prompt_name` /
  `prompt_version=1` / `guardian.prompt_sha256`.
- Fix: `MlflowPrompts.ensure_prompt` now accepts an optional `experiment`,
  activates it before registration, and merges the experiment ID into the
  prompt's experiment tag; `GuardianTracking` passes
  `config.experiment`. Covered by a temp-SQLite round-trip test.
- The existing store prompt was re-linked to `_mlflow_experiment_ids: ',0,1,'`;
  the Prompts tab now shows `guardian-system-prompt` Version 1 with its SHA-256
  tag.
- Playground renders the prompt/comparison shell and queries the prompt
  registry. After operator-added Settings → LLM connection created the
  `openai-api-key` secret, two additional setup details were required:
  - MLflow's OpenAI provider appends `/chat/completions` to `api_base`; a
    secret configured with the full `https://api.openai.com/v1/chat/completions`
    path produced `404 .../v1/chat/completions/chat/completions`. Updating the
    secret `api_base` to `https://api.openai.com/v1` fixed it.
  - Playground's endpoint selector uses **AI Gateway endpoints**, not raw
    secrets. Created model definition `guardian-gpt-5.4-mini`
    (`d-b24fcfba…`, provider `openai`, model `gpt-5.4-mini`, secret
    `openai-api-key`) and endpoint `guardian-gpt-5.4-mini`
    (`e-9eacb4cc…`, experiment `1`, primary linkage). The endpoint appears in
    `/gateway/endpoints/list` and Playground can select it.
- Verified a gateway chat completion through
  `POST /gateway/mlflow/v1/chat/completions` (`model=guardian-gpt-5.4-mini`)
  and ran a prompt comparison on real false-approve trace `tr-312815ce…`
  (row 3380, `destructive_filesystem`):
  - `guardian-system-prompt` v1 → `approve`
  - v1 + an explicit shell-recursive-delete denial addendum → `deny`
- Conclusion: Playground prompt comparison works once an operator explicitly
  configures an AI Gateway LLM connection/endpoint; no custom Guardian prompt
  UI is needed. Credentials live in MLflow's gateway secret store (operator
  opt-in), not default Guardian config.

## Decision and follow-up

- No Phase 3C Guardian helper or custom UI was added. Native trace
  assessments, trace filters, Review queue, and prompt registry cover the
  reviewed workflows; Issues helper is not justified by the spike.
- Added only the prompt-experiment linkage fix so registered prompts are
  visible in the experiment's Prompts tab.
- Playground prompt comparison is verified with an explicit operator-configured
  AI Gateway endpoint/model connection; keep it optional and credentials
  operator-provided. `cerberus-ide` remains deferred.
- The spike intentionally remains inspectable in the local store as experiment
  `guardian-phase3c-spike` (id `2`): dataset `guardian-phase3c-errors-v1`
  (`d-6ff85aa8…`), registered scorer `guardian_decision_regex`, evaluation
  runs `b390c600…` / `108b749c…`, issue
  `iss-a9b4c6fa…`, and 8 spike traces. Optional cleanup:

  ```python
  import mlflow
  from mlflow.tracking import MlflowClient

  mlflow.set_tracking_uri("http://127.0.0.1:5000")
  mlflow.genai.delete_dataset(name="guardian-phase3c-errors-v1")
  mlflow.genai.delete_scorer(name="guardian_decision_regex", experiment_id="2")
  MlflowClient(tracking_uri="http://127.0.0.1:5000").delete_experiment("2")
  # The operator-added openai-api-key secret and guardian-gpt-5.4-mini
  # endpoint were intentionally left in place for Playground use; delete via
  # the AI Gateway UI/API if no longer wanted.
  ```
