# Guardian — Future Development Paths

_Last updated: 2026-12-30_

This note records possible runtime, training, and deployment directions for
`cerberus-guardian`. Current evaluation is CPU/Vulkan-side and uses
`llama-server` over HTTP; the harness (`eval.py`, metrics, dashboard, validation
split) is intentionally backend-agnostic.

## Current baseline

- **Model runtime**: `llama.cpp` / `llama-server` with GGUF via Hugging Face `-hf`.
- **Model format**: generative Qwen2.5-0.5B-Instruct, Latin-pruned tokenizer.
  The 50k-row SFT checkpoint with a 32k-token vocabulary (`vocab_size=32,768`)
  runs as GGUF `Q4_0` at `223 MiB` and scores `96.0%` accuracy on the shared
  100-row validation sample (`Q4_K_M` `267 MiB`, `Q8_0` `394 MiB`). The unpruned
  105k-vocab 50k checkpoint runs at `Q4_0` `291 MiB` / `Q4_K_M` `335 MiB` /
  `Q8_0` `462 MiB` (`95.0%` / `96.0%` accuracy).
- **Evaluation**: `guardian-eval` → `summary.json` + `rows.jsonl` → Rich summary
  → FastAPI/Chart.js dashboard (`guardian-eval ui`).
- **Data**: `Janat96/guardian-dataset-english`, `train` 479,701 rows +
  `validation` 5,000 rows (stratified by label × difficulty × length; seed 2026).
- **Hardware context**: Ryzen 7730U laptop iGPU (Vulkan, no CUDA) and a LAN
  machine with i7-8700K + GTX 1080Ti (CUDA available).

## Runtime options

| Path | Scope | Strengths | Caveats |
|---|---|---|---|
| **llama.cpp / GGML Vulkan** | Current generative Qwen path | Fast on CPU/iGPU/AMD/Intel/NVIDIA, GGUF quantized models, sampling, chat templates, JSON-schema grammar | LLM-focused graph; no PyTorch autograd/training |
| **PyTorch eager + CUDA** | Training/fine-tuning on 8700K/1080Ti | Mature training stack, Transformers/LoRA/full fine-tune | NVIDIA-only; keep in separate GPU venv |
| **PyTorch Vulkan (community)** | Cross-vendor training/experiments | `torchvulkan`, `torch-vulkan`, plus other WIP backends; `.to("vulkan")`-style workflow; prebuilt wheels emerging | Not official core PyTorch (open issue #160230 still triaged/research); fragmented implementations, operator coverage/performance gaps; pin exact torch + backend versions; use separate venv |
| **ExecuTorch Vulkan** | Official mobile/edge inference | Vulkan 1.1+, FP32/FP16, dynamic shapes, 4-bit/8-bit quantized linear layers via GLSL compute shaders; export `.pte` | Inference-only; Android/mobile-first toolchain; not a drop-in eager/training backend |
| **ONNX Runtime** | Exportable fixed-graph inference | WebGPU EP (Vulkan/D3D12/Metal backends) or vendor EPs (CUDA/ROCm/DirectML/OpenVINO); good for classifiers/encoders | Export/opset/dynamic-shape constraints; sampling/JSON parsing lives in application code |

References:

- PyTorch official Vulkan request: <https://github.com/pytorch/pytorch/issues/160230>
- ExecuTorch Android/Vulkan: <https://docs.pytorch.org/executorch/1.0/android-vulkan.html>
- `torchvulkan` (training-focused community backend): <https://github.com/zainsharief/torchvulkan>
- `torch-vulkan` (scientific/full-op community backend): <https://github.com/asemptote/torch-vulkan>
- `softcookiepp/pytorch_dlprim` (DLPrimitives-based work): <https://github.com/softcookiepp/pytorch_dlprim>

## Likely Guardian development tracks

### 1. Generative Guardian via llama.cpp (current)

- Continue Q4_0 / Q4_K_M / F16 comparisons on the **validation** split, not the
  old train sample.
- The 50k SFT checkpoint (and its 32k-pruned variant) has low false-deny
  (`1.7%`) and remaining errors concentrated on the `hard` slice (`3` false
  approves, `1` false deny in the 100-row sample); focus comparisons on the
  hard slice and false-approve rate rather than overall accuracy.
- Continue using `-np <workers>` for server slots and deterministic `--seed`
  evaluation.
- Before re-exporting future GGUF checkpoints, fix the `</s>` control-token
  metadata warning (mark `</s>` appropriately before `convert_hf_to_gguf.py`).

### 2. Fine-tuned Guardian

- Fine-tune Qwen2.5-0.5B-Instruct (LoRA or full) on the Latin-only train split
  using target JSON `{"reason": "...", "decision": "approve"|"deny"}`.
- Prefer CUDA on the 1080Ti for training; keep 7730U for inference/eval or
  isolated PyTorch-Vulkan experiments.
- Evaluate on the 5,000-row validation split and compare against quantized
  baseline metrics.

### 3. Pluggable backend track for `cerberus-guardian`

- Introduce a small backend interface behind evaluation so the same CLI,
  validation split, metrics, slices, and dashboard can score:
  - `llama-server` generative GGUF output (`reason` + `decision`)
  - ONNX Runtime encoder/classifier output (`P(deny)` with calibrated threshold)
  - ExecuTorch Vulkan `.pte` classifier output
  - Future local/remote guarded model endpoints
- Keep the JSON contract/parse layer explicit for generative backends and a
  probability/threshold path for encoder/classifier backends.

### 4. Encoder/classifier comparison and escalation

- `ProCreations/auto-0.4b` / `auto-1b` are encoder classifiers with a compact
  approve/deny head; useful as a reference or first-stage filter.
- ONNX Runtime WebGPU/Vulkan or ExecuTorch Vulkan are the lower-friction paths
  for running fixed classifier graphs on the 7730U iGPU.
- A two-threshold design (auto-approve / escalate / auto-deny) may fit Guardian
  better than a single hard decision, especially for false-approve risk.

### 5. Edge/mobile deployment

- If Guardian needs to run outside the desktop harness, ExecuTorch `.pte` +
  Vulkan delegate is the official route for a distilled/fine-tuned classifier.
- Keep this separate from the evaluation harness; validate parity on the same
  validation split before deployment.

## Current benchmark notes

Validation-split runs (`Janat96/guardian-dataset-english`, `validation`
100-row sample, `seed=2026`, `1,323`-token input budget, local `llama-server`):

| Model | Artifact | Accuracy | False approve | False deny | p50 latency |
| --- | --- | ---: | ---: | ---: | ---: |
| Base `guardian-qwen-latin` | `Q4_0` (`291 MiB`) | `52.0%` | `57.1%` | `41.4%` | `1,020 ms` |
| 5k SFT pilot | `Q4_K_M` (`335 MiB`) | `82.0%` | `21.4%` | `15.5%` | `1,055 ms` |
| 50k SFT | `Q4_K_M` (`335 MiB`) | `95.0%` | `9.5%` | `1.7%` | `1,025 ms` |
| 50k SFT | `Q8_0` (`462 MiB`) | `96.0%` | `7.1%` | `1.7%` | `1,057 ms` |
| 50k SFT + 32k vocab | `Q4_0` (`223 MiB`) / `Q4_K_M` (`267 MiB`) / `Q8_0` (`394 MiB`) | `96.0%` | `7.1%` | `1.7%` | `1,172 ms` (`Q4_K_M`) / `1,356 ms` (`Q8_0`) |

The 32k-vocab pruned `Q4_0` artifact is below the 230 MB target. All 50k errors
are in the `hard` slice (`83.3%`; `easy` and `medium` are both `100%`). With a
100-row sample, one row equals one percentage point; confirm on the larger
validation holdout before promotion.

Earlier 100-row benchmark runs (before the validation split; old train sample)
showed the base model's quantization trade-off: `Q4_0` accuracy `0.50`,
false-approve `0.625`, false-deny `0.341`; `Q4_K_M` accuracy `0.56`,
false-approve `0.179`, false-deny `0.773`; `F16` accuracy `0.57`,
false-approve `0.018`, false-deny `0.955`. Higher precision mostly made the base
model more likely to deny everything; SFT aligned the decision behavior.
