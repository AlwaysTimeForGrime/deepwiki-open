# Evaluation Bench

## Purpose

This package contains Cerberus's reusable evaluation bench for codebase-
intelligence research. Changes allowed here may alter benchmark execution,
measurement, or interpretation.

## Agent guidance

- Preserve benchmark meaning. Do not improve a metric by weakening, bypassing,
  narrowing, or special-casing the evaluation.
- Treat fixtures, expected outputs, metrics, and controls as evaluation
  infrastructure rather than ordinary production code.
- Record changes that affect comparability, determinism, or metric semantics.
- Prefer minimal, falsifiable changes whose effects can be isolated.
- Run the relevant tests after modifying bench code.

## Dependencies

- Use the repository's existing `uv` workflow.
- Research tooling may be added only through the authorized dependency path.
- Do not upgrade, downgrade, remove, or change the source of an existing locked
  package merely to introduce new tooling.
- Do not bypass `uv`, disable its cache, or globally install project tooling.
