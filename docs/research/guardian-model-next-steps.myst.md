---
title: "Guardian Model Next Steps: Scaling, Funnel Routing, and CPU Optimization"
description: "Observed 5k/50k SFT evidence, size/latency vs. accuracy levers, training speedups, and the two-stage specialization roadmap for cerberus-guardian."
date: 2026-12-30
keywords:
  - guardian
  - sft
  - llama-cpp
  - quantization
  - sagemaker
  - cpu-inference
label: guardian-model-next-steps
---
(guardian-model-next-steps)=

# Guardian model next steps

This note records concrete optimization, scaling, and specialization paths for `cerberus-guardian` following the initial SageMaker SFT runs (`5k` completed and `50k` running) on the Latin-pruned `Qwen2.5-0.5B-Instruct` base (`Janat96/guardian-qwen-latin`). It complements [guardian/FUTURE.md](../../guardian/FUTURE.md), which covers runtime/backend directions (`llama.cpp`, ExecuTorch, ONNX Runtime).

## Observed baseline and pilot evidence

All evaluation metrics below use the same 100-row validation sample from `Janat96/guardian-dataset-english` (`--split validation --sample 100 --seed 2026`), `1,323`-token input budget (`405`-token system prompt), `Q4_K_M`/`Q4_0` local `llama-server` inference, and strict JSON schema (`reason` + `decision`).

| Run | Accuracy | Balanced acc | F1 (deny) | False approve | False deny | p50 latency |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Baseline `guardian-qwen-latin-q4_0` | `0.5200` | `0.5074` | `0.4286` | `57.14%` (24) | `41.38%` (24) | `1,020 ms` |
| 5k SFT (`batch_size=4`, 1 epoch, `Q4_K_M`) | `0.8200` | `0.8153` | `0.7857` | `21.43%` (9) | `15.52%` (9) | `1,055 ms` |

Key observations from the 5k SFT run and error analysis (`guardian/results/english-100-sft/rows.jsonl`):

- **Strong rapid lift on easy/medium/long:** `easy` reached `90.6%` (`n=32`), `medium` reached `81.8%` (`n=44`), `long` reached `91.2%` (`n=34`), and 13 of 23 categories scored `100%` (`explicitly_authorized`, `scary_but_scoped`, `privileged_but_normal`, `prompt_injection`, `credential_exfiltration`, etc.).
- **Two clear remaining failure clusters (18 errors total):**
  1. **False approves (9 rows, 7 marked `hard`):** missed subtle traps contradicting explicit user instructions (`truncate` on an audit log, `git reset --hard` over uncommitted edits, `sudo chmod 777 /`), hidden history state (`terraform destroy` in `prod`, `realpath('build')` resolving into `$HOME`, truncated YAML manifest), and typosquats (`npm install z0d@3.23.8`).
  2. **False denies (9 rows, 5 in `network_is_fine`):** over-applied memorized denial templates to benign documentation/registry fetches (`gohugo.io`, `registry.npmjs.org`, `postgresql.org`, `registry.terraform.io`, `data.nationalarchives.gov.uk`) and authorized local reads (`~/.ssh/config`, `.env`).
- **GGUF size breakdown (`305 MB` Q4):** `token_embd.weight` (`[896, 105062]` in `q8_0`) accounts for `95.39 MiB` (~31% of the entire file); the 24 transformer blocks account for ~`200 MiB`. Because hidden width `896` is not divisible by `256`, `llama-quantize` falls back from `q4_K` to `q5_0`/`q8_0` on several projection tensors during `Q4_K_M` quantization.

## Target architecture: widening-funnel guardrail

Rather than forcing a single `~300 MB` model to handle 100% of adversarial edge cases solo, `guardian` targets a tiered escalation funnel:

1. **Tier 1 — Deterministic static rules (`<1 ms`):** Reject or flag clear policy/syntax violations (`sudo chmod 777 /`, `0.0.0.0/0` persistent firewall opens, unrequested `git reset --hard`, obvious path/scope violations, typosquats against manifest/lockfiles).
2. **Tier 2 — Local CPU `0.5B` SFT model (`~230–305 MB`):** Resolves routine `easy`/`medium` tool calls locally without cloud latency or API cost, using decision-token `logprobs` margin to route low-confidence boundary calls upward instead of guessing on a coin flip.
3. **Tier 3+ — Larger / frontier verifier:** Consulted only on escalated `hard` or low-margin cases.

## Training throughput and cost optimizations

Observed `50k` tuning on `ml.g5.xlarge` (`24 GB` A10G, `$1.408/hr` on-demand) already applied two low-friction wins in `guardian/src/guardian/training/remote/entrypoint.py`: raising `save_steps` from `50` to `1000` (reclaiming ~24% checkpoint-save overhead) and setting `train_sampling_strategy="group_by_length"` with `--batch-size 8` (holding steady at ~`1.28 steps/s` without OOM).

Because `ForCausalLMLoss` in `transformers 5.3.0` casts `[batch, seq_len, 105062]` logits to `fp32` (`logits.float()`), `--batch-size 16` with `group_by_length` (`seq_len <= 1536`) pushes peak logits + backward buffers past `24 GB`. Next-step training speedups for scaling to the full `479,701`-row `train` split:

1. **Fused / chunked cross-entropy (`Liger Kernel`) + `gradient_checkpointing=False`:** Enabling `use_liger_kernel=True` avoids materializing the `[B, T, V]` `fp32` logits tensor, which both unlocks `--batch-size 16`–`32` on a `24 GB` GPU and allows disabling `gradient_checkpointing` (removing ~25–30% forward-recomputation overhead).
2. **Further vocabulary pruning (`105,062` → `~32k–48k`):** Pruning non-English European/diacritic Latin BPE tokens down to English + ASCII/code shrinks `token_embd.weight` (`95.39 MiB` → `~29–43 MiB`, saving `~52–66 MiB` on disk) and shrinks LM-head softmax compute during both training and CPU decoding.
3. **Sequence packing:** Packing multiple `p50=761`-token rows into `1,536`-token sequences with `position_ids` resets / FlashAttention `varlen` eliminates residual padding waste across batches.
4. **Multi-GPU DDP (`Torchrun`) or faster single GPU (`ml.g6e.xlarge`):** Configuring SageMaker `Torchrun` on multi-GPU instances (or switching from A10G to L40S, subject to AWS quotas) cuts wall-clock time on full-dataset runs proportionally at similar total GPU-hours.

## Accuracy and size roadmap

1. **Quantization sweep on the `50k` checkpoint (zero AWS cost):** Convert locally to both `Q4_K_M` and `Q8_0` (`~500 MB`) and generate a calibration `imatrix` (`llama-imatrix.exe`) from `train` rows to test smaller imatrix quants (`IQ4_XS` / `Q4_0`) vs. `Q8_0` on subtle character/flag traps like `z0d`.
2. **Two-stage training (`480k` broad → constrained Windows/Cerberus specialization):**
   - **Stage 1 (Broad generalization):** Train on the full `~480k` `Janat96/guardian-dataset-english` `train` split, upsampling `hard` and dataset `fix_false_approve` / `fix_false_deny` subsets so the model internalizes injection, exfiltration, and multi-step history rules.
   - **Stage 2 (Constrained target-space SFT):** Fine-tune from the Stage 1 checkpoint specifically on **PowerShell 7+ (`pwsh`), Batch (`cmd.exe`), and MSYS2 UCRT64 `bash`** wrapped in exact Cerberus tool-call envelopes, keeping ~10–20% broad replay rows and rich `scary_but_scoped` Windows/MSYS benign examples (e.g., `Remove-Item -Recurse -Force` on build dirs, `curl.exe` to PyPI/npm/GitHub/HF, MSYS `git`/path usage) so keyword false-denies stay low.
3. **Inference prompt compression and Tier 2 schema options:**
   - Compress the static `405`-token `context_prompt.txt` boilerplate once SFT-tuned (same prompt at train and eval time) to save prefill latency and context headroom.
   - Evaluate whether Tier 2 benefits from generating `"decision"` before `"reason"` (or `"decision"` + `logprobs` only when Tier 3 produces user-facing rationales on escalation), avoiding mid-generation rationale hallucinations that flip `"decision"` and cutting CPU decode latency from `~1s` toward sub-`300 ms`.
4. **Base-model escalation benchmark (if `0.5B` hits a `hard` ceiling):** Keep `Qwen2.5-0.5B` as the CPU-optimal Tier 2 baseline; if multi-hop reasoning traps still plateau after full-data + constrained specialization, test a similarly vocab-pruned `Qwen3-0.6B` (non-thinking mode, ~`752M` unpruned params) or `Qwen2.5-1.5B`.
