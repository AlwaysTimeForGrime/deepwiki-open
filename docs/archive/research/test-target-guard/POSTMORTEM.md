# Postmortem: required test-target execution guard

**Status:** falsified experimental candidate; closed. No repair or further
optimization was performed after the valid holdout result.

## Failure mode and attempted invariant

A combined test command can report success even when a requested test area
contributes no tests, leading an SWE agent to claim validation it did not
perform. The proposed deterministic guard ran each explicitly declared pytest
target separately and required a successful runner exit, at least one ordinary
passing test, and no failed or errored tests. Undeclared paths, including
manual-only directories, were outside its scope. The declaration's completeness
remained a project responsibility.

## Results

- **Development:** the final candidate scored 18/18, with zero false accepts,
  false rejects or detected guard crashes. These were disclosed development
  cases, not evidence of generalization.
- **Independent holdout:** the frozen candidate produced 9/10 expected outcomes:
  three correct acceptances, six expected rejections, one false acceptance,
  zero false rejections, zero guard crashes, zero configuration failures and
  zero evaluator failures. The fixture, harness, expectation and candidate
  hashes matched before and after the single evaluation.
- **Counterexample:** `unexpected_pass_only` declared one test marked
  `pytest.mark.xfail(strict=False)` that unexpectedly passed. The predeclared
  expectation was rejection because an XPASS is not an ordinary passing test.
  The guard accepted it and reported `1 tests passed`. A test-level
  `strict=False` overrides the guard's global `xfail_strict=true` setting;
  its JUnit-based counting therefore mistook this XPASS for an ordinary pass.

The earlier 21/21 holdout evaluated an earlier candidate and is not validation
of this final revision. The independent ten-case holdout was initially stopped
before candidate execution because of an evaluator hash-parser error; the
unchanged artifacts were subsequently hash-verified and evaluated once.

## Learning and disposition

A successful process plus a JUnit testcase lacking failure/error/skipped
markers is not sufficient evidence of an ordinary pytest pass. Development
success did not establish the invariant. The observed false acceptance
falsifies this candidate; it does not establish that all possible deterministic
approaches to the failure mode are impossible.

No change to ADR-002 or repository policy is justified by this result. The
candidate remains experimental and is not wired into CI.

## Evidence

- Frozen review candidate: `cc21be90f057ff5fca2a17acb8ff242bc16996b6`;
  copied in `candidate/`, with `guard.py` SHA-256
  `bd1b1c580ef692efd07ea7b07ca9a7b5ee143d658513ec35f447d9c5274b3e96`.
- Development cases and scorer: `candidate/dev.json` and
  `candidate/measure.py`; research records: `development/experiment-log.jsonl`.
- Independent holdout: `holdout/harness.py`, `holdout/expected.json`,
  `holdout/fixtures/`, hash manifests and case-level `holdout/results/`.
  Fixture manifest SHA-256:
  `4139b98127b7237349eebfa66614dd18a5e87c56c813d47bcdc8f5fb9a4ead4c`;
  harness SHA-256:
  `469ea34961a3c54684d8654c6271d8b20b3479057fe6992f5628cc97d0570c70`;
  expectations SHA-256:
  `d939f1b1f087c6f8aa107d1344b2ae116c9cea8fa0749d3b7f0b3b0db6040ce5`.
- Counterexample input: `holdout/fixtures/unexpected_pass_only/tests/test_delta.py`;
  observed result: `holdout/results/unexpected_pass_only/`.
