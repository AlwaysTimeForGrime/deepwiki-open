---
title: "Guardian AutoRound GGUF export and benchmark path"
description: "Evaluate Intel AutoRound as an optional, isolated GGUF quantization path for Guardian models alongside the existing llama.cpp quantize pipeline, with local GGUF evaluation and same-protocol benchmark gates."
date: 2026-12-30
keywords:
  - guardian
  - quantization
  - autoround
  - gguf
  - llama.cpp
  - model-size
  - benchmark
label: adr-0016
---

# Guardian AutoRound GGUF export and benchmark path

- **Status:** Proposed
- **Decision owner:** Guardian (`training/`)
- **Consulted:** Project Owner (Sol)
- **Supersedes:** none
- **Related:** [Guardian README](../../training/README.md), [Guardian FUTURE](../../training/FUTURE.md), [Guardian SageMaker training design](../superpowers/specs/2026-12-18-guardian-sagemaker-train-design.md), [Guardian Qwen Latin SFT model card](https://huggingface.co/Janat96/guardian-qwen-latin-sft), [intel/auto-round](https://github.com/intel/auto-round)

## Context and Problem Statement

`cerberus-training` ships a compact CPU-only Guardian model for tool-call
authorization. The current 50k-row SFT checkpoint (`Janat96/guardian-qwen-latin-sft`)
is a ~0.45B-parameter Qwen2 model (`24` layers, `hidden_size=896`,
`vocab_size=105,062`, tied embeddings) fine-tuned with full-weight,
completion-only SFT. On the shared 100-row validation sample (`seed=2026`) it
scores `95.0%` with `Q4_K_M` and `96.0%` with `Q8_0`; errors are concentrated in
the `hard` slice.

The product has a firm **230 MB model-size target** with CPU-only inference.
Trimming the vocabulary from `105,062` to `32,768` on the 50k checkpoint
(`guardian-qwen-latin-sft-50k-32k`) holds `96.0%` accuracy on the same sample
and produces a `Q4_0` artifact of `223 MiB` (`233.9 MB` decimal), below the
target; the unpruned `Q4_0` is `291 MiB` (`305 MB`). Quantization quality
remains product-critical: smaller/aggressive artifacts must preserve accuracy
on the same evaluation protocol, especially the hard slice and false-approve
rate.

Today Guardian has one quantization path:

- `training/src/cerberus_training/training/remote/entrypoint.py` clones `llama.cpp`,
  converts the fine-tuned model to an F16 GGUF, builds/runs `llama-quantize`,
  and uploads the result from inside the SageMaker training job.
- `training/src/cerberus_training/server.py` always starts `llama-server` with
  `-hf <model_repo>`, and `guardian-eval` assumes a Hugging Face GGUF repo.
  There is no first-class way to evaluate a local GGUF file or compare two
  quantization backends on identical inputs.

Intel's `intel/auto-round` project published a December 2026 update with:

- **Quantization-Aware Distillation (QAD)** results recovering low-bit accuracy
  (demonstrated at 2-bit on an 8B model; marked WIP).
- A recommended calibration mix for ≥4-bit weight quantization of **75%
  UltraChat + 25% OpenCode**, explicitly aimed at reasoning and agent/coding
  compatibility.
- GGUF export support for `Q4_0`, `Q4_K_M`, and related llama.cpp formats,
  though GGUF export is labeled experimental and uses llama.cpp converters.

Should Guardian adopt an optional AutoRound-backed GGUF quantization and
benchmark path, isolated from the GPU training job, so quantization recipes can
be compared and promoted against the existing llama.cpp path on the same
evaluation protocol?

## Decision Drivers

- **230 MB firm target:** quantization quality must be measurable, not assumed;
  the path must support experiments on both the unpruned 105k-vocab model and
  the 32k-vocab pruned checkpoint.
- **Same-protocol comparison:** every quantization candidate must be evaluated
  on the same Guardian dataset/split/sample/seed, prompt, sampling settings, and
  JSON schema as the llama.cpp baseline.
- **Cost separation:** calibration and quantization should not add GPU-billed
  SageMaker training time or force AutoRound dependencies into every training
  job.
- **Fail-closed quality gates:** AutoRound is an experiment until it proves no
  accuracy and false-approve regression on held-out evaluation data; the
  existing llama.cpp path must remain available.
- **No evaluation leakage:** calibration data must be documented and kept
  separate from evaluation rows; generic and Guardian-specific mixes must be
  comparable.
- **Low core footprint:** Guardian evaluation and CPU inference must continue to
  work without AutoRound installed.
- **Local artifact workflow:** evaluate a local GGUF before uploading it to the
  Hugging Face Hub.
- **Evidence over hype:** QAD is WIP and demonstrated at 2-bit/8B; standard
  AutoRound 4-bit recipes are the first experiment, and QAD is deferred until
  standard recipes show a remaining gap.

## Considered Options

- **Option 1: Optional, isolated AutoRound quantize/export command + generic
  local-GGUF evaluation + same-protocol benchmark (Selected).**
  Add a Guardian-owned adapter around AutoRound CLI/API behind an optional
  dependency/environment, support local `llama-server -m` evaluation, and
  compare AutoRound output with the llama.cpp baseline in a reproducible report.
- **Option 2: Status quo — llama.cpp `llama-quantize` only.**
  Keep the single in-training export path and evaluate only uploaded Hub models.
- **Option 3: Replace llama.cpp download/clone/quantize inside the SageMaker
  remote training entrypoint with AutoRound.**
  Make AutoRound part of every GPU training job and produce AutoRound GGUF as
  the default artifact.
- **Option 4: Adopt QAD/LoRA distillation immediately as the quantization
  path.**
  Run quantization-aware distillation instead of standard post-training
  quantization.
- **Option 5: External/manual quantization script or temp Hub upload only.**
  Keep no first-class Guardian command; operators run AutoRound manually and
  upload GGUFs to compare.
- **Option 6: Full pluggable quantizer framework (Strategy/Adapter/Registry
  port) up front.**
  Create a general quantization backend abstraction before validating a second
  backend.

## Decision Outcome

Chosen option: **Option 1 — add an optional, isolated AutoRound GGUF
quantization/export path in Guardian with local GGUF evaluation and a
same-protocol benchmark gate**, because it enables reproducible evaluation of
AutoRound's calibration benefits without changing the default training pipeline
or committing to QAD.

The decision is:

1. **Add a Guardian-owned quantization command** (for example
   `guardian-eval quantize` or an equivalent CLI surface) that runs a pinned
   AutoRound version via a subprocess/Python adapter for `gguf:q4_0` and
   `gguf:q4_k_m` recipes, accepts a configurable calibration dataset/mix and
   `nsamples`/`seqlen`, writes GGUF output plus a reproducibility manifest, and
   does not upload to Hugging Face unless explicitly requested.
2. **Default calibration for the first experiment** is AutoRound's recommended
   ≥4-bit mix (`75% UltraChat + 25% OpenCodeInstruct`), with Guardian-specific
   calibration as a separate comparison. The selected calibration dataset,
   source revision, and sample count are recorded in the manifest; evaluation
   split rows must never be used for calibration.
3. **Add generic local GGUF support** to Guardian's `llama-server` launcher and
   evaluation settings: local `.gguf` paths spawn `-m <path>`, while existing
   Hugging Face repo specs continue to use `-hf <repo>`. This is a general
   evaluation capability, not an AutoRound-only branch.
4. **Add a benchmark/comparison workflow** that runs the same Guardian eval on
   baseline llama.cpp GGUF and AutoRound GGUF artifacts and reports size, p50
   latency, accuracy, balanced accuracy, F1 (deny), false approve, false deny,
   invalid JSON, and hard-slice accuracy. The 100-row sample is the fast loop;
   promotion requires a larger fixed sample (e.g. 500 rows) when comparing
   close results.
5. **Keep quantization outside the GPU training job.** AutoRound is not added
   to `training/src/cerberus_training/training/remote/requirements.txt` or the SageMaker
   remote entrypoint by default. Quantization runs locally (CPU where practical)
   or as a separately submitted job, using the fine-tuned checkpoint from the
   Hub or local storage.
6. **Keep the llama.cpp path as the baseline and fallback** until AutoRound
   qualifies on the shared evaluation protocol and size target.
7. **Defer QAD and a pluggable quantizer framework.** Standard AutoRound GGUF is
   tested first. QAD is a later experiment if standard 4-bit quantization leaves
   a measurable hard-slice/false-approve gap. A full backend framework is not
   justified for one additional backend; a narrow adapter is sufficient.

## Design Invariants

1. **Additive, reversible path:** The existing llama.cpp conversion/quantize
   path and `guardian-eval` behavior remain functional; AutoRound is additive
   and opt-in.
2. **Dependency isolation:** AutoRound is an optional Guardian extra or separate
   environment. Importing `guardian.cli`, `guardian.server`, or the base
   evaluation path must not require AutoRound; missing AutoRound must produce an
   actionable diagnostic only when the quantization command is invoked.
3. **No training-job coupling:** The SageMaker remote entrypoint and its
   requirements stay free of AutoRound unless a future, separately accepted ADR
   changes that decision.
4. **Local GGUF evaluation is backend-agnostic:** `guardian-eval` can evaluate
   any local GGUF via `llama-server -m` and can still use Hub GGUF via `-hf`;
   path resolution is explicit and does not change default Hub behavior.
5. **Calibration/eval firewall:** Evaluation rows (`validation` split or any
   configured holdout) never enter calibration. The benchmark records enough
   metadata to prove which calibration data produced each quantized artifact.
6. **Identical evaluation protocol:** Quantizer comparisons use the same model
   checkpoint, dataset/split/sample/seed, prompt, sampling settings, JSON schema,
   and `llama-server` runtime. Metrics and hard-slice slices are reported side by
   side.
7. **Reproducibility manifest:** Each AutoRound run records at least the source
   model/revision, AutoRound version, recipe/arguments, calibration dataset/mix
   and sample count, seed, output filename(s), byte size, and SHA-256 digest.
8. **Explicit promotion:** AutoRound GGUF is not auto-uploaded or treated as the
   default artifact; promotion requires a no-regression review on the agreed
   evaluation gate and the model card/ADR evidence to be updated.
9. **Trust and credential boundary:** AutoRound GGUF export uses llama.cpp
   converters/tokenizer code; only trusted models are exported, HF tokens are
   not printed or written into manifests, and publication to the Hub is an
   explicit operator action.
10. **Size target is not assumed:** The 32k-vocabulary pruned checkpoint's
    `Q4_0` artifact is `223 MiB` and reaches `96.0%` on the 100-row sample, but
    AutoRound and any other candidate must still be benchmarked on the final
    pruned-vocab checkpoint and verified at the larger fixed sample before
    promotion.

### Consequences

- **Good:**
  - Gives Guardian a repeatable way to test whether calibration-aware
    quantization preserves accuracy on the hard slice before changing defaults.
  - Enables local evaluation of candidate GGUF files without temporary Hub
    uploads or leaking artifacts.
  - Keeps GPU training focused and cheap; quantization can run on a cheap CPU or
    separate job.
  - Preserves the proven llama.cpp baseline while allowing AutoRound to become a
    promoted path only with evidence.
  - Produces reproducible manifests and benchmark results for model-card/ADR
    updates and future vocabulary-pruned artifacts.
- **Bad / risks:**
  - AutoRound's GGUF export is experimental and depends on llama.cpp converters;
    version drift can break compatibility with the pinned `llama-server`.
  - Calibration data can overfit or shift behavior; results must be checked on
    held-out broad and hard data, not only the target style.
  - Adds an optional dependency surface and benchmark maintenance burden.
  - Local GGUF path support adds CLI/config surface and needs careful path
    handling and tests.
  - QAD remains unpromised and may require separate teacher/distillation work if
    standard AutoRound is insufficient.
  - The 230 MB target is met by the 32k-vocabulary pruned `Q4_0` artifact
    (`223 MiB`), so AutoRound's value is quantization-quality comparison and
    headroom, not the only route to the size target; vocabulary pruning itself
    remains outside this decision.
- **Neutral:**
  - Training speedups (Liger/packing/gradient checkpointing), further
    vocabulary-pruned retraining, Stage 2 Windows/OpenCode specialization, and
    QAD remain separate tracks with their own evaluation evidence.

### Confirmation

1. **Unit tests (no AutoRound required):**
   - Command construction validates scheme/format, calibration spec, output
     directory, and rejects unsupported formats/empty identifiers.
   - Manifest writer records source model, AutoRound args/version, calibration
     metadata, output size, and SHA-256.
   - `guardian.server.build_server_args` uses `-m <path>` for an explicit local
     GGUF path and `-hf <repo>` for Hub specs, preserving existing arguments.
   - Calibration guard rejects evaluation split identifiers/rows from
     calibration inputs.
   - Base Guardian test suite runs cleanly without the optional AutoRound
     dependency installed.
2. **Integration/benchmark validation:**
   - Run AutoRound `gguf:q4_0` and `gguf:q4_k_m` on
     `Janat96/guardian-qwen-latin-sft` with the documented calibration recipe,
     then verify both artifacts load in the pinned `llama-server`.
   - Evaluate AutoRound and current llama.cpp `Q4_0`/`Q4_K_M`/`Q8_0` artifacts
     on the same `validation` sample (`seed=2026`), first at 100 rows and then at
     a larger fixed sample (≥500) before promotion.
   - Compare accuracy, balanced accuracy, F1 (deny), false approve, false deny,
     invalid JSON, hard-slice accuracy, p50 latency, and file size; verify no
     evaluation rows were used for calibration.
3. **Decision gate:**
   - Promote AutoRound only if it matches or improves the baseline's evaluation
     behavior, especially false-approve rate, and meets or beats the `223 MiB`
     pruned `Q4_0` artifact on the final pruned-vocab checkpoint; otherwise
     remain on llama.cpp and record the negative result.
   - Confirm the SageMaker remote requirements and entrypoint are unchanged by
     this decision.
   - Update this ADR's status to `Accepted` only after the path and benchmark
     gates are implemented and validated.

### Proposed Solution Outline

```text
training/src/cerberus_training/quantization.py   # optional AutoRound adapter, manifest, benchmark helpers
training/src/cerberus_training/cli.py            # guardian-eval quantize/benchmark commands (names illustrative)
training/src/cerberus_training/server.py         # local .gguf -> llama-server -m ; Hub -> -hf
training/tests/test_quantization.py     # command/manifest/calibration-firewall tests
training/tests/test_server.py           # local GGUF arguments + existing Hub behavior

flow:
  HF/local SFT checkpoint
    -> (optional) AutoRound GGUF Q4_0 / Q4_K_M + manifest
    -> local llama-server (-m) evaluation
    -> compare against llama.cpp baseline on same Guardian eval
    -> explicit promote/upload only if quality + size gates pass
```

Suggested benchmark sequence:

1. Quantize the existing 50k checkpoint (105k vocab) and the 32k-vocabulary
   pruned 50k checkpoint with standard AutoRound `Q4_0` and `Q4_K_M`; use
   default 75% UltraChat + 25% OpenCode calibration first.
2. Evaluate baseline llama.cpp and AutoRound GGUFs on the shared 100-row
   validation sample with identical server/eval settings.
3. If promising, repeat on a fixed ≥500-row hard-inclusive sample, using the
   `223 MiB` 32k-pruned `Q4_0` artifact as the size/quality baseline.
4. Record results in the model card before making any AutoRound artifact the
   default.

## Pros and Cons of the Options

### Option 1: Optional Isolated AutoRound Path + Local Eval + Benchmark (Selected)

- **Good**, because it tests a promising quantization/tooling improvement
  without risking the existing training pipeline or default model behavior.
- **Good**, because local GGUF evaluation and reproducible manifests benefit
  every future quantization experiment, not only AutoRound.
- **Good**, because calibration and promotion evidence are explicit and
  auditable.
- **Neutral**, because a narrow adapter is enough; no general plugin system is
  needed yet.
- **Bad**, because AutoRound GGUF export is experimental and adds another tool
  version to maintain and validate.

### Option 2: Status Quo — llama.cpp Quantize Only

- **Good**, because there is no new dependency or code path.
- **Bad**, because there is no structured way to test whether calibrated
  quantization preserves accuracy on the hard slice or whether an alternative
  quantizer improves on the `223 MiB` 32k-pruned `Q4_0` baseline.

### Option 3: Replace Training-Job Quantization With AutoRound

- **Good**, because every training run would emit the preferred quantizer
  automatically.
- **Bad**, because AutoRound installation/calibration would consume billed GPU
  time and make training failures depend on an experimental quantizer; it also
  violates the separation of training and artifact optimization.

### Option 4: Adopt QAD/LoRA Distillation Immediately

- **Good**, because Intel's QAD results show large low-bit recovery potential.
- **Bad**, because QAD is marked WIP and demonstrated at 2-bit on an 8B model;
  adopting it before standard 4-bit AutoRound results would add teacher
  infrastructure and cost without evidence for this 0.45B Guardian task.

### Option 5: Manual Scripts/Temporary Hub Uploads Only

- **Good**, because no Guardian code changes are required initially.
- **Bad**, because experiments are not reproducible, sharing requires Hub
  uploads, and comparisons can silently diverge in eval settings or calibration
  data.

### Option 6: Full Pluggable Quantizer Framework

- **Good**, because future backends would share one interface.
- **Bad**, because there is only one alternative backend under evaluation;
  premature Strategy/Registry abstraction adds code without evidence and can
  obscure the straightforward llama.cpp-vs-AutoRound comparison.

## More Information

- [intel/auto-round](https://github.com/intel/auto-round) — Toolkit and release
  notes; GGUF format support and recipes.
- [AutoRound QAD accuracy notes](https://github.com/intel/auto-round/blob/main/docs/qad_acc.md) —
  WIP 2-bit distillation results (Qwen3-8B W2A16G64; MATH-500 etc.).
- [AutoRound calibration dataset study](https://github.com/intel/auto-round/blob/main/docs/calibration_acc.md) —
  4-bit+ calibration mix recommendation (75% UltraChat + 25% OpenCode) and
  overfitting caveats.
- [AutoRound step-by-step guide](https://github.com/intel/auto-round/blob/main/docs/step_by_step.md) —
  installation, GGUF export formats, recipes, and `trust_remote_code` /
  converter caveats.
- [Guardian Qwen Latin SFT model card](https://huggingface.co/Janat96/guardian-qwen-latin-sft) —
  current 50k checkpoint metrics and quantized artifact sizes; the 32k-vocab
  pruned checkpoint's `Q4_0` artifact is `223 MiB` at `96.0%` on the 100-row
  validation sample.
- [Guardian README](../../training/README.md) — training/eval CLI behavior and
  current SageMaker/llama.cpp flow.
- Implementation notes: `training/src/cerberus_training/training/remote/entrypoint.py`
  (current llama.cpp export), `training/src/cerberus_training/server.py` (current `-hf`
  server args), `training/src/cerberus_training/cli.py` (CLI command surface).
