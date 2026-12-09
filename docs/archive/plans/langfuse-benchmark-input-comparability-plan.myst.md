---
title: "Input Comparability in Langfuse Benchmark Comparisons"
description: "Plan for auditing canonical question-set fingerprints in Langfuse cohort comparisons."
keywords:
  - "langfuse"
  - "benchmark"
  - "input-provenance"
  - "comparison"
---
(langfuse-benchmark-input-comparability-plan)=
# Input Comparability in Langfuse Benchmark Comparisons

```{note} Status
Implementation plan. Comparability annotations are derived from canonical run
records; the records and question artifacts remain authoritative and local.
```

## Objective

Help researchers spot comparisons that use different or incompletely recorded
question sets. `RunRecord.input.questions_digest` already fingerprints the
question file. The comparison should report whether that digest matches across
all baseline and candidate replicates, without exporting the digest itself.

## Design and boundaries

- Classify the input question set as `matched`, `mismatch`, or `unverified`:
  `matched` means every run has the same non-empty digest; `mismatch` means
  multiple different non-empty digests exist; otherwise the evidence is
  `unverified` because at least one run lacks a digest.
- Include only that bounded status label in comparison trace metadata/output.
  Never send the digest, question content, or a digest-derived ID to Langfuse.
- By default, preserve existing comparison behavior and report the status even
  when it is `mismatch` or `unverified`.
- Add `--require-matched-questions` to reject any cohort comparison unless all
  runs have the same recorded digest. Validate locally before creating a
  Langfuse client or sending data.
- Do not change metric calculations, trace/score identities, canonical records,
  result indexes, endpoint safety, or other export fields.

## Implementation

1. Add a local question-digest status classifier and integrate its bounded label
   into the replicated comparison metadata and output.
2. Add the strict CLI flag and fail-closed behavior for mismatch/unverified
   cases.
3. Add focused tests for all three statuses, strict rejection, and the absence
   of raw question digests from exported structures.
4. Update the Langfuse operations guide and generated LLM indexes.
5. Smoke matching and mismatched synthetic inputs against local Lite; verify
   trace/session through its observations API, and verify status propagation
   with a fake-client export contract test because Lite omits metadata on read.
   Confirm strict mismatches fail before export.

## Acceptance criteria

- Identical non-empty question digests produce `matched`; multiple distinct
  non-empty digests produce `mismatch`; any missing digest without a mismatch
  produces `unverified`.
- Default mode emits the status without changing existing score values or IDs.
- `--require-matched-questions` permits only `matched` and rejects the other
  statuses before Langfuse client creation.
- The trace contains no question digest or question content; canonical run
  records and result catalogs are unchanged.

## Execution record

- Added `question_set_status` to comparison trace metadata and output, plus
  `--require-matched-questions`. The raw digest is not included in export
  structures; the default mode does not alter score values or identities.
- `bench/tests/test_langfuse_bench_run.py`: 17 tests passed. Coverage includes
  all statuses, strict rejection, unchanged IDs/scores, and fake-client
  verification that the status reaches trace metadata/output without the
  fingerprint.
- Local Lite accepted a strict matched comparison and a default mismatched
  comparison. The strict mismatch was rejected before export. Observations API
  confirmed traces `b115ef809f6c58e69b95ded78956bb49` and
  `cfd62c7e13ba59b6ae0c6eb38df84d17` in the expected session. Lite's public
  observations response omits metadata/output, so status read-back from the
  live service was unavailable; the fake-client contract test covers it.

- `moon run docs:generate-llms && moon run docs:check` passed; generated LLM
  indexes were current and the MyST build/link checks succeeded.
