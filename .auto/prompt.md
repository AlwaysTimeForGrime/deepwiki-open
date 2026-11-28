# Autoresearch: ADR-002 guardrail holdout generalization

## Objective
Measure whether the existing documentation-hygiene regression suite catches realistic guardrail failures that were not represented in the original nine-mutant development corpus. This is a one-shot evaluation of the current tests, not a prompt to tune those tests against these cases.

## Metrics
- **Primary**: `holdout_detection_pct` (%; higher is better) = caught holdout cases / 4 × 100.
- **Secondary**: `holdout_killed`, `holdout_total`, `false_accepts` (lower is better), `measurement_seconds`.

The clean control must pass. A mutant is caught only when `bench/tests/test_docs_hygiene.py` fails on its isolated repository copy. The original nine-mutant corpus and `.auto/measure.py` are unchanged.

## How to Run
`bash .auto/measure.sh` runs a clean control and four frozen holdout mutants in disposable repository copies, then emits `METRIC name=value` lines. `.auto/checks.sh` runs the full repository checks after a passing measurement.

## Frozen Holdout Cases
See `.auto/holdout-cases.md` for the predeclared behavioral contracts and mutation construction. These cases are not part of the original nine and will not be modified or reweighted to improve the score.

## Files in Scope
- `.auto/holdout_measure.py`, `.auto/measure.sh`, `.auto/prompt.md`, and `.auto/holdout-cases.md` (harness/session documentation only).
- `bench/tests/test_docs_hygiene.py` and production guard files are **read-only during this initial evaluation**.

## Off Limits
- Do not modify the existing tests or the four holdout mutations before the baseline evaluation.
- Do not edit or reweight the original development corpus.
- All mutations run only in disposable copies. Do not modify generated documentation or user data in the working tree.
- No LLM judgments or network access in measurement; no new dependencies.

## Evaluation Protocol
1. Verify the clean control passes.
2. Run the unchanged existing test suite once against each frozen mutant.
3. Record the holdout score and surviving cases as an assessment, not an optimization win.
4. If test changes are later authorized, treat these cases as disclosed development data and reserve a separate untouched holdout for evaluating those changes. Do not claim this same set remains blind after using it to tune tests.

## What's Been Tried
The original fixed nine-mutant development corpus reached 9/9 caught (100%). That score is narrow and saturated; this separate holdout asks whether the tests generalize beyond those examples. The prior session log and prompt are preserved under `.auto/archive/`.
