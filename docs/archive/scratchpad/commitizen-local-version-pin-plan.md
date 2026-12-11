---
status: "Completed"
date: "2026-12-04"
scope: "Local Commitizen installation and helper guidance"
---

# Plan: Align local Commitizen with CI

## Observed friction

Azure Pipelines and GitHub Actions both pin Commitizen 4.20.1, while the README tells users to install the unpinned latest `commitizen` package and `scripts/cz.ps1` repeats that unpinned install instruction. The current local executable happens to be 4.20.1, but a later `uv tool install commitizen` can drift from CI and change local bump/check behavior.

## Decision

Pin the documented local installation to the same Commitizen version used by both CI checks. Keep the existing `cz.ps1` forwarding model; only make its missing-tool message match the pinned install command. No CI, release, version, or tag changes.

## Scope

- Update the setup command in `README.md` to install `commitizen==4.20.1`.
- Update the `scripts/cz.ps1` missing-tool message to give the pinned command.
- Verify the helper reports version 4.20.1 and regenerate/check documentation.

## Execution steps

1. Change the local install instruction to `uv tool install commitizen==4.20.1`.
2. Align the wrapper's actionable missing-tool message with that command.
3. Run `pwsh -File scripts/cz.ps1 version` to verify the installed helper path, then regenerate LLM indexes and run the docs contract.

## Acceptance criteria

- Local install instructions match the 4.20.1 version used in both CI workflows.
- The wrapper's missing-tool guidance is pinned and actionable.
- No version bump, changelog, tag, or CI behavior changes.
- Helper and docs checks pass.

## Execution record

Completed. Local setup and the wrapper's missing-tool guidance now use Commitizen 4.20.1, matching CI. The helper reports `4.20.1`; no version, changelog, tag, or CI behavior changed.

Verification: `pwsh -File scripts/cz.ps1 version` returned `4.20.1`; LLM indexes regenerated; `moon run root:docs` passed with 19 hygiene tests and 17 existing `langsmith` deprecation warnings.
