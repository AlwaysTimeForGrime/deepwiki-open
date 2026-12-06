---
title: "Bootstrap Uncertainty for Langfuse Benchmark Comparisons"
description: "Plan for deterministic, opt-in confidence intervals around replicated benchmark median differences."
keywords:
  - "langfuse"
  - "benchmark"
  - "bootstrap"
  - "uncertainty"
---
(langfuse-benchmark-bootstrap-uncertainty-plan)=
# Bootstrap Uncertainty for Langfuse Benchmark Comparisons

```{note} Status
Implementation plan. This adds descriptive uncertainty intervals to replicated
cohort comparisons; it does not make a promotion or significance decision.
```

## Objective

A median delta and spread show central change and variability, but not how
uncertain the cohort-to-cohort median difference is. Add an opt-in independent
percentile bootstrap that resamples each cohort separately, estimates the
candidate-minus-baseline median-difference distribution, and publishes its
interval through Langfuse.

## Statistical and compatibility contract

- `--bootstrap-samples N` enables the calculation (`100 <= N <= 50_000`);
  zero, the default, disables it. `--confidence-level` defaults to `0.95` and
  must be strictly between zero and one when bootstrapping.
- Each bootstrap draw resamples each cohort with replacement at its original
  size, independently of the other cohort. The statistic is candidate sample
  median minus baseline sample median. Use the two-sided percentile interval
  with linear interpolation between adjacent ordered bootstrap draws.
- Derive the PRNG seed from stable cohort run IDs, metric name, and bootstrap
  configuration. Reordering input paths must not change interval values or IDs.
- Keep raw median deltas unchanged. Export `delta.median.ci_lower` and
  `delta.median.ci_upper`; when a metric direction is explicitly declared,
  also export direction-aligned `effect.ci_lower` and `effect.ci_upper` with
  correctly reversed bounds for minimize metrics.
- Add bootstrap settings to trace metadata/output and identity only when enabled;
  without the option, existing output and trace/score IDs remain unchanged.
- Intervals are exploratory estimates under independent, identically sampled
  replicates. They are not hypothesis tests, significance labels, or guarantees
  of coverage, especially with small replicate counts. Do not export per-run
  metric values or a random seed.

## Implementation

1. Add validation, deterministic resampling, and interpolated percentile helpers.
2. Integrate raw and direction-aligned interval scores, metadata, output
   definitions, and configuration-aware deterministic identities.
3. Add focused coverage for numerical bounds, deterministic ordering, directional
   bound reversal, invalid configuration, unchanged disabled behavior, and score
   identity changes when bootstrap settings change.
4. Update the Langfuse guide and generated LLM indexes.
5. Compare cohorts with bootstrap enabled against local Lite; verify aggregate
   interval scores and stable trace/session identity. Check the default path
   still submits its legacy score set.

## Acceptance criteria

- A constant shift between constant-valued cohorts produces an exact point
  interval equal to that shift; general intervals are deterministic and ordered.
- A minimize metric's effect interval is the negated raw interval with bounds
  swapped; maximize preserves the raw bounds.

- Invalid sample counts and confidence levels fail before client creation.
- Bootstrapping is opt-in and leaves legacy score values/IDs unchanged when
  disabled. Enabled settings affect identity deterministically.
- Langfuse receives aggregate statistics only; no per-run observations or seed.
- Focused tests, docs checks, and local Lite smoke pass; the default 10,000-draw
  path for a small comparison completes promptly.

## Execution record

- Added deterministic independent resampling, percentile bounds, raw delta
  intervals, and direction-aligned effect intervals. Bootstrap settings appear
  in comparison metadata/output and affect trace/score IDs only when enabled.
- `bench/tests/test_langfuse_bench_run.py`: 19 tests passed, including exact
  constant-shift bounds, deterministic input ordering, minimize-bound reversal,
  configuration-dependent identities, disabled behavior, and invalid options.
- Final local Lite smoke accepted a 10,000-draw comparison and submitted 20
  directional/interval scores in 3.316 seconds end-to-end; trace
  `e3608e5b5d575196af10bbd39183cbe4` appeared in the expected session.
- A bootstrap-disabled comparison submitted the legacy 10-score set; trace
  `902d61a0c01a587dac6aef70efe2ed91` appeared in its expected session. A
  99-draw request was rejected before export.
- Lite's observations API exposes trace/session/name but omits output and
  metadata. Numerical interval values and metadata/output definitions were
  checked through unit tests instead of claiming live read-back.

- `moon run docs:generate-llms && moon run docs:check` passed; LLM indexes,
  documentation hygiene, MyST build, and link checks succeeded.
