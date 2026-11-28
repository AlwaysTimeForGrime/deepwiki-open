# Autoresearch: Deterministic SWE-agent patch guardrails

## Objective
Use ADR-002 as the model for adding deterministic, executable protection against common SWE-agent patch failures. Do not trust an agent's assertion that a change is correct; make the failure observable to scripts, tests, pre-commit, or CI.

The first slice is documentation/context hygiene plus integrity of the guardrail wiring. The fixed mutation corpus in `.auto/measure.py` applies nine representative bad patches in disposable repository copies and runs `bench/tests/test_docs_hygiene.py` against each. A mutant is caught only when the deterministic test suite fails on it. The clean control must pass.

## Metrics
- **Primary**: `mutation_score_pct` (%; higher is better) = caught mutants / fixed mutant count × 100.
- **Secondary**: `mutants_killed`, `mutants_total`, `false_accepts` (lower is better), `measurement_seconds` (lower is better).

The fixed corpus must not be weakened, removed, or reweighted to improve the score. If a mutant is invalid, document why and replace it only with an equally consequential, reproducible failure mode.

## How to Run
`bash .auto/measure.sh` runs the isolated mutation benchmark and emits `METRIC name=value` lines. `.auto/checks.sh` runs the bench tests and repository documentation guards after a passing measurement.

## Files in Scope
- `.auto/` experiment files and fixed measurement harness.
- `bench/tests/test_docs_hygiene.py`.
- `scripts/check_agents_md_size.py`, `scripts/generate_llms_txt.py`, `scripts/check_generated_docs.py`.
- `.pre-commit-config.yaml` and `.github/workflows/docs-hygiene.yml`.
- Add a focused Python guard/check only when a measured mutant demonstrates a real gap.

## Off Limits
- Do not use an LLM as part of measurement or treat model-written claims as evidence.
- Do not modify unrelated benchmark publishing, application behavior, generated docs by hand, dependencies, or external services.
- Do not edit the fixed mutant set to inflate results. Do not delete user data or run mutations outside temporary copies.
- Keep the work isolated on `autoresearch/adr002-swe-guardrails-2026-11-27`; do not merge to `main` automatically.

## Constraints
- No network access or new dependencies in the measurement.
- Clean baseline and correctness checks must pass; no false positives on the unmutated repository.
- Each experiment must improve the primary metric to be kept. Equal/worse results are discarded; log actionable failure details in ASI.
- Changes should be small, explainable, deterministic, and safe to run repeatedly.

## What's Been Tried
- Baseline inspection: ADR-002 has deterministic AGENTS size/chain checks, generated-doc freshness, and pre-commit/CI wiring. Existing tests mostly validate the clean repository; they reuse the generator's own enumeration and do not yet exercise every negative/fail-closed path. The first measurement will quantify those gaps before changes are retained.
