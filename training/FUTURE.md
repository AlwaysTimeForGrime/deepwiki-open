# Guardian — Future Development Paths

_Last updated: 2026-12-18_

This note records possible runtime, training, and deployment directions for
`cerberus-guardian`. Current evaluation is CPU/Vulkan-side and uses
`llama-server` over HTTP; the harness (`eval.py`, metrics, dashboard, validation
split) is intentionally backend-agnostic.

## Current baseline

- **Model runtime**: `llama.cpp` / `llama-server` with GGUF via Hugging Face `-hf`.
- **Model format**: generative Qwen2.5-0.5B-Instruct, Latin-pruned tokenizer,
  GGUF Q4_0 (other quantizations tested: Q4_K_M, F16).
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
- Tune prompt/decision-rule alignment first; current higher-precision variants
  are extremely conservative (high false-deny), so quantization is not the only
  variable.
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

Early 100-row benchmark runs (before the validation split; old train sample)
showed:

- Q4_0: accuracy 0.50, false-approve 0.625, false-deny 0.341
- Q4_K_M: accuracy 0.56, false-approve 0.179, false-deny 0.773
- F16: accuracy 0.57, false-approve 0.018, false-deny 0.955

These are reference points only; higher precision mostly made the base model
more likely to deny everything. Prompt/training alignment and validation-split
benchmarking are needed before treating any variant as best.
