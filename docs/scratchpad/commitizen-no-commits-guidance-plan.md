---
status: "Completed"
date: "2026-12-04"
scope: "Commitizen release workflow guidance"
---

# Plan: Explain the no-commits bump result

## Observed friction

After establishing the configured `0.0.1` tag on the current `HEAD`, `cz bump --yes` returned `[NO_COMMITS_FOUND] No new commits found.` The command behaved as designed: there were no eligible commits after the baseline. Existing README and human-workflow text still said no tags existed and did not explain this no-op, so the documented release path was stale and the failure looked unexpected.

## Decision

Keep Commitizen's fail-closed default. Clarify that a normal bump requires at least one eligible conventional commit after the matching baseline tag; `NO_COMMITS_FOUND` means no release bump was created. Do not recommend `--allow-no-commit` except for an explicitly intended version-only release. Replace time-sensitive claims about the repository currently having no tags with durable setup instructions.

## Scope

- Update the release instructions in `README.md` and `docs/human-workflow.myst.md`.
- Add the concise precondition to `docs/agent-workflow.myst.md` so an agent interprets the result correctly.
- Regenerate LLM indexes and run `moon run root:docs`.
- Do not change `cz.yaml`, source code, version, tags, or release commits.

## Execution steps

1. State how to establish a baseline tag matching `cz.yaml` before the first release.
2. Explain that a normal bump needs eligible conventional commits after that baseline and that `NO_COMMITS_FOUND` creates no release.
3. Warn against `--allow-no-commit` unless a version-only release is explicitly authorized.
4. Remove stale claims that no tag exists or that a fixed preview version is always proposed.
5. Regenerate generated documentation and run the documentation contract.

## Acceptance criteria

- Release instructions match the current `cz.yaml` and remain accurate as tags change.
- The observed no-commit result and its safe next step are explicit.
- No version, changelog, tag, or release state changes occur.
- Generated documentation and docs checks pass.

## Execution record
Completed. README, human workflow, and agent workflow now explain the baseline and eligible-commit requirements, the `NO_COMMITS_FOUND` no-op, and when not to use `--allow-no-commit`. Removed stale claims about current tag state. No version, tag, or release state changed.

Verification: LLM indexes regenerated; `moon run root:docs` passed with 19 hygiene tests and 17 existing `langsmith` deprecation warnings.
