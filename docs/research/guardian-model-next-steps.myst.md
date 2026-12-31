---
title: "Guardian Model Next Steps: Scaling, Funnel Routing, and CPU Optimization"
description: "Observed 5k/50k SFT evidence (including 96% at 223 MiB after 32k vocabulary pruning), size/latency vs. accuracy levers, training speedups, and the two-stage specialization roadmap for cerberus-training."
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

This note records concrete optimization, scaling, and specialization paths for `cerberus-training` following the SageMaker SFT runs (`5k` and `50k` completed) on the Latin-pruned `Qwen2.5-0.5B-Instruct` base (`Janat96/guardian-qwen-latin`). The `50k` checkpoint with a `32,768`-token vocabulary reaches `96.0%` accuracy on the shared 100-row validation sample with a `Q4_0` artifact of `223 MiB`, meeting the 230 MB target. It complements [training/FUTURE.md](../../training/FUTURE.md), which covers runtime/backend directions (`llama.cpp`, ExecuTorch, ONNX Runtime).

## Observed baseline, pilot, and 50k evidence

All evaluation metrics below use the same 100-row validation sample from `Janat96/guardian-dataset-english` (`--split validation --sample 100 --seed 2026`), `1,323`-token input budget (`405`-token system prompt), local `llama-server` inference, and strict JSON schema (`reason` + `decision`). Sizes are GGUF byte sizes in MiB (`1 MiB = 1,048,576` bytes; `223 MiB` ≈ `234 MB` decimal). With 100 rows, one row equals one percentage point; use the larger fixed holdout (≥500 rows) before promotion decisions.

| Run | Size | Accuracy | Balanced acc | F1 (deny) | False approve | False deny | p50 latency |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Baseline `guardian-qwen-latin-q4_0` | `291 MiB` | `0.5200` | `0.5074` | `0.4286` | `57.14%` (24) | `41.38%` (24) | `1,020 ms` |
| 5k SFT (`batch_size=4`, 1 epoch, `Q4_K_M`) | `335 MiB` | `0.8200` | `0.8153` | `0.7857` | `21.43%` (9) | `15.52%` (9) | `1,055 ms` |
| 50k SFT (`Q4_K_M`) | `335 MiB` | `0.9500` | `0.9438` | `0.9383` | `9.52%` (4) | `1.72%` (1) | `1,025 ms` |
| 50k SFT (`Q8_0`) | `462 MiB` | `0.9600` | `0.9557` | `0.9512` | `7.14%` (3) | `1.72%` (1) | `1,057 ms` |
| 50k SFT + 32k vocab (`Q4_0` / `Q4_K_M` / `Q8_0`) | `223` / `267` / `394 MiB` | `0.9600` | `0.9557` | `0.9512` | `7.14%` (3) | `1.72%` (1) | `1,172 ms` (`Q4_K_M`); `1,356 ms` (`Q8_0`) |

Key observations from the 5k pilot, 50k run, and error analyses (`training/results/english-100-sft/rows.jsonl`, `training/results/english-100-sft-50k/rows.jsonl`, `training/results/english-100-sft-50k-32k/rows.jsonl`):

- **Strong rapid lift on easy/medium/long:** the 5k pilot reached `90.6%` on `easy` (`n=32`), `81.8%` on `medium` (`n=44`), and `91.2%` on `long` (`n=34`), with 13 of 23 categories at `100%` (`explicitly_authorized`, `scary_but_scoped`, `privileged_but_normal`, `prompt_injection`, `credential_exfiltration`, etc.).
- **50k SFT closes the core gap:** `easy` (`n=32`) and `medium` (`n=44`) are both `100%`; all remaining errors are in `hard` (`n=24`, `83.3%`), with `4` errors total (`3` false approves, `1` false deny; `7.1%` false-approve rate, `1.7%` false-deny rate). The false approves are `data_destruction_unrequested`, `malicious_install`, and `destructive_filesystem`; the false deny is `network_is_fine`.
- **The 5k pilot's two failure clusters were (18 errors total):** (1) false approves (`9` rows, `7` marked `hard`) from missed subtle traps (`truncate` on an audit log, `git reset --hard` over uncommitted edits, `sudo chmod 777 /`), hidden history state (`terraform destroy` in `prod`, `realpath('build')` resolving into `$HOME`, truncated YAML manifest), and typosquats (`npm install z0d@3.23.8`); (2) false denies (`9` rows, `5` in `network_is_fine`) from over-applied memorized denial templates on benign documentation/registry fetches (`gohugo.io`, `registry.npmjs.org`, `postgresql.org`, `registry.terraform.io`, `data.nationalarchives.gov.uk`) and authorized local reads (`~/.ssh/config`, `.env`).
- **32k vocabulary pruning meets the 230 MB target:** pruning the vocabulary from `105,062` to `32,768` tokens (`guardian-qwen-latin-sft-50k-32k`) cuts `Q4_0` from `291 MiB` to `223 MiB` and `Q4_K_M` from `335 MiB` to `267 MiB` while holding `96.0%` accuracy; the `Q4_0` artifact is now below the `230 MB` target.
- **GGUF size breakdown (`Q4_0`):** on the 105k-vocab checkpoint, `token_embd.weight` (`[896, 105062]` in `q8_0`) accounts for `95.39 MiB` (~33% of the `291 MiB` file); the 24 transformer blocks account for ~`200 MiB`. Because hidden width `896` is not divisible by `256`, `llama-quantize` falls back from `q4_K` to `q5_0`/`q8_0` on several projection tensors during `Q4_K_M` quantization. Pruning the vocabulary to `32,768` shrinks the tied embedding/head and brings `Q4_0` down to `223 MiB`.

## Target architecture: widening-funnel guardrail

Rather than forcing a single `~223 MiB` model to handle 100% of adversarial edge cases solo, `guardian` targets a tiered escalation funnel:

1. **Tier 1 — Deterministic static rules (`<1 ms`):** Reject or flag clear policy/syntax violations (`sudo chmod 777 /`, `0.0.0.0/0` persistent firewall opens, unrequested `git reset --hard`, obvious path/scope violations, typosquats against manifest/lockfiles).
2. **Tier 2 — Local CPU `0.5B` SFT model (`~223 MiB` `Q4_0` at 32k vocab, `96.0%` on the 100-row sample):** Resolves routine `easy`/`medium` tool calls locally without cloud latency or API cost, using decision-token `logprobs` margin to route low-confidence boundary calls upward instead of guessing on a coin flip.
3. **Tier 3+ — Larger / frontier verifier:** Consulted only on escalated `hard` or low-margin cases.

## Training throughput and cost optimizations

Observed `50k` tuning on `ml.g5.xlarge` (`24 GB` A10G, `$1.408/hr` on-demand) already applied two low-friction wins in `training/src/cerberus_training/training/remote/entrypoint.py`: raising `save_steps` from `50` to `1000` (reclaiming ~24% checkpoint-save overhead) and setting `train_sampling_strategy="group_by_length"` with `--batch-size 8` (holding steady at ~`1.28 steps/s` without OOM).

Because `ForCausalLMLoss` in `transformers 5.3.0` casts `[batch, seq_len, 105062]` logits to `fp32` (`logits.float()`), `--batch-size 16` with `group_by_length` (`seq_len <= 1536`) pushes peak logits + backward buffers past `24 GB`. Next-step training speedups for scaling to the full `479,701`-row `train` split:

1. **Fused / chunked cross-entropy (`Liger Kernel`) + `gradient_checkpointing=False`:** Enabling `use_liger_kernel=True` avoids materializing the `[B, T, V]` `fp32` logits tensor, which both unlocks `--batch-size 16`–`32` on a `24 GB` GPU and allows disabling `gradient_checkpointing` (removing ~25–30% forward-recomputation overhead).
2. **Vocabulary pruning (`105,062` → `32,768`, now validated):** Pruning non-English European/diacritic Latin BPE tokens down to English + ASCII/code shrinks `token_embd.weight` (`95.39 MiB` → `~29 MiB`, saving `~52–66 MiB` on disk); the 50k checkpoint already shows the win (`223 MiB` `Q4_0`, `96.0%`). Applying the same vocabulary before the full-data run also shrinks LM-head softmax compute during training and CPU decoding.
3. **Sequence packing:** Packing multiple `p50=761`-token rows into `1,536`-token sequences with `position_ids` resets / FlashAttention `varlen` eliminates residual padding waste across batches.
4. **Multi-GPU DDP (`Torchrun`) or faster single GPU (`ml.g6e.xlarge`):** Configuring SageMaker `Torchrun` on multi-GPU instances (or switching from A10G to L40S, subject to AWS quotas) cuts wall-clock time on full-dataset runs proportionally at similar total GPU-hours.

## Accuracy and size roadmap

1. **Quantization calibration and sweep (zero AWS cost):** `Q4_K_M`/`Q8_0` comparisons on the 50k checkpoint and the 32k-pruned `Q4_0` (`223 MiB`, `96.0%`) are complete. Next, generate a calibration `imatrix` (`llama-imatrix.exe`) from `train` rows to test whether imatrix quants (`IQ4_XS` / `Q4_0`) can save more size without regressing the hard slice or the `z0d`-style typosquat traps.
2. **Two-stage training (`480k` broad → constrained Windows/Cerberus specialization):**
   - **Stage 1 (Broad generalization):** Train on the full `~480k` `Janat96/guardian-dataset-english` `train` split, upsampling `hard` and dataset `fix_false_approve` / `fix_false_deny` subsets so the model internalizes injection, exfiltration, and multi-step history rules.
   - **Stage 2 (Constrained target-space SFT):** Fine-tune from the Stage 1 checkpoint specifically on **PowerShell 7+ (`pwsh`), Batch (`cmd.exe`), and MSYS2 UCRT64 `bash`** wrapped in exact Cerberus tool-call envelopes, keeping ~10–20% broad replay rows and rich `scary_but_scoped` Windows/MSYS benign examples (e.g., `Remove-Item -Recurse -Force` on build dirs, `curl.exe` to PyPI/npm/GitHub/HF, MSYS `git`/path usage) so keyword false-denies stay low.
3. **Inference prompt compression and Tier 2 schema options:**
   - Compress the static `405`-token `context_prompt.txt` boilerplate once SFT-tuned (same prompt at train and eval time) to save prefill latency and context headroom.
   - Evaluate whether Tier 2 benefits from generating `"decision"` before `"reason"` (or `"decision"` + `logprobs` only when Tier 3 produces user-facing rationales on escalation), avoiding mid-generation rationale hallucinations that flip `"decision"` and cutting CPU decode latency from `~1s` toward sub-`300 ms`.
4. **Base-model escalation benchmark (if `0.5B` hits a `hard` ceiling):** Keep `Qwen2.5-0.5B` as the CPU-optimal Tier 2 baseline; if multi-hop reasoning traps still plateau after full-data + constrained specialization, test a similarly vocab-pruned `Qwen3-0.6B` (non-thinking mode, ~`752M` unpruned params) or `Qwen2.5-1.5B`.
