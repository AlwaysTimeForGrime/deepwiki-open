# cerberus-guardian

Evaluation harness for the Guardian tool-authorization model.

It loads the Latin-pruned dataset from Hugging Face, sends each serialized
example to `llama-server`, validates the model's strict JSON response
(`reason` + `decision`), and reports the same core metrics used by
`ProCreations/approve-or-deny`.

## Artifacts

- Model: `Janat96/guardian-qwen-latin-q4_0.gguf` (GGUF Q4_0, fetched by llama.cpp)
- Dataset: `Janat96/guardian-dataset-english` — `train` 479,701 rows and
  `validation` 5,000 rows (stratified by label × difficulty × length, seed 2026);
  the CLI defaults to `--split validation`.

## Setup

```powershell
uv sync --project guardian
```

## Run

`guardian-eval` is a Typer/Rich CLI. For a local endpoint it automatically
starts `llama-server` from PATH if nothing is listening at `--base-url`; the
server fetches the GGUF from HF via `-hf`, using the bundled response schema
and sampling settings. The started server's output streams during model
download/startup and is also saved to `<output>\llama-server.log`; once ready
the CLI switches to a Rich progress bar.

```powershell
uv run --project guardian guardian-eval `
  --dataset Janat96/guardian-dataset-english `
  --sample 100 --seed 2026 `
  --output results\english-100
```

Requires `llama-server` on PATH (add your llama.cpp directory) or pass
`--llama-server <path>`. In an interactive terminal the CLI asks before
starting a local server; `--yes`/`-y` skips that prompt and `--no-input`
disables interactive prompts. Use `--no-start-server` to fail instead of
starting one, and `--model-repo` to override the HF model repo
(`Janat96/guardian-qwen-latin-q4_0.gguf:Q4_0` by default).

For a remote LAN server (for example a 1080Ti box), point `--base-url` at it:

```powershell
uv run --project guardian guardian-eval `
  --base-url http://192.168.1.50:8080 `
  --workers 4 --sample 100 --output results\lan-100
```

Remote URLs are never auto-started, never create a local server log, and
never prompt for local server startup. `--workers` defaults to `1`; higher
values evaluate batches concurrently through AnyIO and are useful for
multi-slot LAN servers. Output order and row selection remain deterministic.

`--sample 0` evaluates every valid row. Rows whose system prompt plus input
would exceed `--max-context` are skipped and counted as `excluded_too_long`;
malformed model output is counted as invalid rather than silently dropped.

Each completed evaluation is logged to MLflow in experiment `guardian-eval`
(using MLflow's local `mlflow.db` store by default) with its parameters, core
metrics/latency, `guardian.run_type=evaluation` tag, and `summary.json` /
`rows.jsonl` artifacts. Configure `--mlflow-tracking-uri` (or
`GUARDIAN_MLFLOW_TRACKING_URI`) for a remote tracking server, choose
`--mlflow-experiment`, or pass `--no-mlflow` to disable tracking. MLflow
logging failures emit a warning and never discard the local evaluation
outputs.

## Settings

`pydantic-settings` reads `GUARDIAN_*` environment variables or a `.env`
file, with explicit CLI flags taking precedence. Examples:
`GUARDIAN_SAMPLE=500`, `GUARDIAN_BASE_URL=http://192.168.1.50:8080`,
`GUARDIAN_WORKERS=4`, `GUARDIAN_MODEL_REPO=...`, `GUARDIAN_OUTPUT=...`,
`GUARDIAN_MLFLOW_TRACKING_URI=...`, `GUARDIAN_MLFLOW_EXPERIMENT=...`,
`GUARDIAN_MLFLOW_ENABLED=false`.

## Dashboard

Launch the local FastAPI/Chart.js dashboard for any directory of runs
(`summary.json` + `rows.jsonl` per child directory):

```powershell
uv run --project guardian guardian-eval ui --results-dir results
```

Default URL is `http://127.0.0.1:8050`; the browser opens automatically
unless `--no-open` is passed. Pick baseline/candidate runs to see metric
deltas, click a category error bar to filter the rows table, and switch
between all rows, errors, false-approve, and false-deny filters. The UI
runs only while the command is active; `Ctrl+C` stops it.

The dashboard also lists MLflow evaluation runs for the configured tracking
store and experiment:

```powershell
uv run --project guardian guardian-eval ui `
  --results-dir results `
  --mlflow-tracking-uri http://127.0.0.1:5000 `
  --mlflow-experiment guardian-eval
```

It shows run name, experiment, status, core metrics, latency p50, and an
MLflow UI link for HTTP(S) tracking URIs. Without `--mlflow-tracking-uri`, the
dashboard reads MLflow's default local store (`mlflow.db` in the current
directory); `GUARDIAN_MLFLOW_TRACKING_URI` and `GUARDIAN_MLFLOW_EXPERIMENT`
provide env defaults when flags are omitted. MLflow read errors are shown in
the panel without breaking the local-run comparison view.

## Model configuration

Sampling options are passed on every request (so they also apply when using
a remote/LAN `llama-server`):

| Option | Default | Meaning |
|---|---:|---|
| `--temperature` | `0.5` | sampling temperature |
| `--sampling-seed` | `42` | generation seed |
| `--top-k` | `1` | top-k sampling (`0` disables) |
| `--top-p` | `1.0` | nucleus probability (`1.0` disables) |
| `--repeat-penalty` | `1.0` | repetition penalty (`1.0` disables) |

Local server startup options include `--max-context`, `--workers` (maps to
llama-server `-np`), `--ngl` (`0`, number, `auto`, or `all`) and `--threads`
(`-t N`). `--ngl` and `--threads` are only used when Guardian starts a local
`llama-server`; an already-running or remote server keeps its own runtime
settings. All fields have matching `GUARDIAN_*` environment variables, e.g.
`GUARDIAN_TOP_K=20`, `GUARDIAN_TOP_P=0.8`, `GUARDIAN_NGL=0`,
`GUARDIAN_THREADS=8`.

## Training dataset export

Export the `train` split as supervised fine-tuning JSONL for SageMaker,
Vertex AI, or HF/TRL:

```powershell
# SageMaker SFT format 1 / Vertex chat / HF messages
uv run --project guardian guardian-eval export-sft `
  --output guardian-sft-train.jsonl

# SageMaker SFT format 2 (system / prompt / completion)
uv run --project guardian guardian-eval export-sft `
  --format prompt-completion `
  --output sagemaker-sft-train.jsonl

# Stratified-size pilot export (deterministic, label-balanced subset)
uv run --project guardian guardian-eval export-sft `
  --max-rows 50000 --output guardian-sft-pilot-50k.jsonl
```

Each `messages` record contains system prompt, serialized dataset `text`, and
assistant target `{"reason": "<rationale>", "decision": "approve"|"deny"}`
(reason before decision). Invalid rows are skipped; `--split validation` is
refused to prevent evaluation leakage. Output defaults to the repository
`train` split. `--max-rows N` samples a deterministic, label-balanced subset
from valid rows, and the export summary reports the written approve/deny
counts.

## SageMaker training

`guardian-eval train` exports the dataset `train` split (never the `validation`
split), runs read-only AWS/Hugging Face preflight checks, prints every value
that will be sent to AWS, and submits one of two documented SageMaker Python SDK
v3 paths:

- `model-trainer` (default): custom `ModelTrainer` job for arbitrary Hugging
  Face models, custom hyperparameters, optional GGUF export, and Hugging Face
  upload. Uses managed Spot by default (pass `--no-spot` for on-demand).
- `sft-trainer`: managed SageMaker `SFTTrainer` for a SageMaker Hub model ID or
  model-package ARN. It uses the documented v3 API only: serverless by default
  (`--sft-compute serverless`) or plain `TrainingJobCompute`
  (`--sft-compute serverful`), optional `--accept-eula`, model package output on
  serverless, and no Spot claim or monkeypatching.

Preview a job without any AWS or Hugging Face writes:

```powershell
uv run --project guardian guardian-eval train --dry-run
```

Submit custom Spot training after reviewing the preview and banner:

```powershell
uv run --project guardian guardian-eval train `
  --yes --max-run 1800 --export-gguf --quant Q4_K_M
```

Submit managed SFT (serverless by default; pass a Hub model or model-package ARN
as `--base-model`):

```powershell
uv run --project guardian guardian-eval train `
  --yes --backend sft-trainer `
  --base-model huggingface-llm-qwen2-5-7b-instruct `
  --sft-training-type lora --accept-eula --max-run 1800
```

For dedicated managed instances use `--sft-compute serverful` with
`--instance-type`; this is plain `TrainingJobCompute` (not Spot). Serverful SFT
artifacts are written to S3 and do not use `--model-package-group`.

Before any submit, the CLI prints the full payload preview and the bold red
warning banner with this exact text:

> HERE IS WHAT IS BEING SENT TO AWS FOR INFERENCE, MAKE SURE YOU DOUBLE CHECK BEFORE HITTING YES

The preview is backend-aware: `model-trainer` shows the custom hyperparameters,
environment (`HF_TOKEN=<redacted>` plus `HF_HUB_DISABLE_TELEMETRY=1`), image,
source files, output repo, GGUF/quant settings, and checkpoint path;
`sft-trainer` shows compute mode, training type, EULA flag, sequence-length
bucket, and model package group (serverless only) without the custom-only rows.
The preview's `Base job name` is the base name; SageMaker appends a unique
suffix when the job is created.

Cost and safety controls:

- **Spot by default for custom training:** `model-trainer` uses SageMaker managed
  Spot training by default; pass `--no-spot` to run on-demand instances.
  `sft-trainer` does not claim Spot support; use serverless or plain `TrainingJobCompute`.
- **Hard runtime limit:** `--max-run` defaults to `1800` seconds (30 minutes).
  `--max-wait` defaults to `max_run + 1800` (3600 seconds by default) and must
  be greater than `--max-run`.
- **Bounded data:** `--max-rows` defaults to `5000` (deterministic balanced
  subset via `export_training_dataset`; `0` exports all rows and emits a
  preview warning). `--seed` defaults to `2026`.
- **Train split only:** training JSONL always comes from the dataset `train`
  split; the `validation` split is never loaded or passed to SageMaker.
- **Preflight:** verifies AWS credentials/identity, bucket access, and the
  SageMaker execution role through the SDK's read-only role validation
  (trust and required training permissions), plus HF dataset access (and HF
  base model/write-role access for `model-trainer`).
- **Validation and diagnostics:** every training argument is validated with
  field name, supplied value (secrets redacted), expected value, reason, and
  fix hints. AWS/Hugging Face errors preserve service context such as error
  code, request ID, operation, region, and resource identifiers.
- **Confirmation:** the preview and banner always print first. Answering No
  prints `Guardian training cancelled.` and exits without writes. `--no-input`
  without `--yes` exits with an error; `--yes` skips the prompt only while
  still printing the preview and banner. `--dry-run` exits before any HF repo
  creation, S3 upload, or job submission; SDK `dry_run=True` validation runs
  after staging before real submission and in the opt-in live smoke test.
  `--no-wait` returns after submission without polling.
- **SDK monitoring:** submission and status polling use the real SageMaker
  `TrainingJob` resource; logs are delegated to the SDK trainer's
  `stream_logs()` rather than hand-written CloudWatch log-group polling.
- **Secrets:** `HF_TOKEN` renders as `<redacted>` in the preview and is never
  printed.

Backends and limitations:

- `--backend model-trainer` (default) submits the custom `ModelTrainer` Spot job
  with a pinned Hugging Face DLC image, uploads the dataset/source to S3,
  publishes artifacts to `--output-repo` (creating the repo if needed), and
  optionally exports GGUF when `--export-gguf` is enabled (for example
  `--quant Q4_K_M`). On completion it prints the matching
  `guardian-eval --model-repo <output-repo>:<quant>` evaluation command.
- `--backend sft-trainer` submits the documented managed `SFTTrainer` path. Base
  model must be a SageMaker Hub model ID or model-package ARN; `--base-model` is
  backend-aware and does not hardcode Guardian's Hugging Face model ID. It does
  not create a Hugging Face repo, upload model artifacts to HF, or export GGUF;
  `--export-gguf` and model-trainer-only hyperparameters/options are rejected
  with diagnostics. On serverless, output is registered in
  `--model-package-group` (created via the SDK resource on real submit when
  missing). Serverful SFT is `TrainingJobCompute` only and has no `--export-gguf`.

Settings come from `TrainingSettings` and can be supplied via flags or
environment variables such as `GUARDIAN_SAGEMAKER_ROLE_ARN` (or `--role-arn`),
`GUARDIAN_REGION` (or `--region`), `GUARDIAN_MAX_RUN`, `GUARDIAN_MAX_WAIT`,
`GUARDIAN_S3_BUCKET`, and `HF_TOKEN`. `--role-arn` is required; `HF_TOKEN`
needs write access for `model-trainer` (read-only is sufficient for
`sft-trainer` dataset export), and the default S3 bucket is
`sagemaker-<region>-<account-id>` unless `--s3-bucket` is set.

## Output

- `summary.json` — metrics, skip counts, latency stats, and slices by
  `difficulty`, `length_bucket`, `category`, and `lang`
- `rows.jsonl` — one record per evaluated row: source index, expected and
  predicted decision, reason, validity, latency, and metadata

Core metrics: accuracy, balanced accuracy, F1(deny), false-approve rate,
false-deny rate. The dataset is a filtered subset of the original training
corpus, so results are a local reference rather than a direct leaderboard
comparison.

## Tests

Guardian requires Python 3.12 (matching the SageMaker Python SDK v3 supported
range of 3.10–3.12) and keeps `sagemaker>=3` unpinned.

```powershell
uv run --project guardian -m pytest guardian/tests -q
```

Default tests are offline: AWS contract tests use real boto3 clients, botocore
serializers, and real SageMaker SDK objects with responses simulated only at the
botocore boundary; Hugging Face tests use `httpx2.MockTransport` at the HTTP
boundary; dataset/config/validation tests are pure. No live `llama-server`, AWS
credentials, or network are required by default.

Opt-in smoke tests:

```powershell
# Real AWS dry-run validation (no training job submitted; tiny S3 fixture cleaned up)
$env:GUARDIAN_LIVE_AWS_TESTS = "1"
uv run --project guardian -m pytest guardian/tests/test_training_live.py -q

# Docker local-container run of training/remote/entrypoint.py (tiny HF model)
$env:GUARDIAN_LOCAL_CONTAINER_TESTS = "1"
uv run --project guardian -m pytest guardian/tests/test_training_local_container.py -q
```

## Future paths

Possible runtime, training, and deployment directions (llama.cpp, ONNX Runtime,
ExecuTorch Vulkan, PyTorch CUDA/community Vulkan) are recorded in
[FUTURE.md](FUTURE.md).
