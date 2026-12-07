---
title: "Human Workflow"
description: "A practical workstation-to-pull-request workflow for contributing to deepwiki-open."
keywords:
  - contribution
  - workflow
  - azure-devops
  - documentation
---
(human-workflow)=
# Human workflow

This guide covers the normal path from a local change to a validated pull request. The shorter [agent workflow](agent-workflow.myst.md) explains the non-interactive and worktree-safety rules for automated contributors. Repository-specific commands and constraints live in the root [AGENTS.md](../AGENTS.md).

## 1. Start from a safe worktree

1. Read the root `AGENTS.md` and the nearest `AGENTS.md` for the area you will change.
2. Check the current branch and `git status`. Preserve existing local work; do not clean or reset files you did not create.
3. Start from an up-to-date `main` and create a topic branch **before editing or committing**. `main` is protected by required Azure DevOps Build Validation; use a pull request rather than pushing directly to it.

## 2. Use the repository's environments

- API and retrieval commands belong in `api/.venv`.
- Benchmark and evaluation commands belong in `bench/.venv`, or use the explicit `uv run --project bench ...` form used by CI.
- Read the relevant project manifest before adding or changing dependencies. Keep lockfiles and tool versions consistent with existing workflow configuration.

## 3. Make and verify the change

Keep the change focused and follow the closest subsystem guidance. For active authored docs under `docs/`, use MyST Markdown (`*.myst.md`) and consult the [migration plan](documentation-compiler-spike-plan.myst.md). `docs/archive/` and `docs/scratchpad/` are outside the migration scope; `AGENTS.md` routers stay plain Markdown.

After editing documentation, run `moon run docs:generate-llms` if source changes affect generated indexes, then run `moon run root:docs` to execute the documentation checks used locally and in CI. Generation is separate from the check task; never hand-edit generated output.
For OpenWiki regeneration and the current ADO/GitHub automation boundary, see the [OpenWiki workflow](openwiki-workflow.myst.md).

For code, run the focused test and static-check commands for the affected subsystem and callers. Fix failures caused by the change; identify unrelated existing failures rather than hiding them.

## 4. Commit with useful metadata

Use `type(scope): summary`; the scope identifies the changed subsystem, not the contributor. Examples:

```text
feat(bench): report retrieval cost
fix(api): preserve request-local history
ci(azure): validate pull-request commits
```

The `commit-msg` hook runs `cz check`. On Windows, use the interactive Commitizen helper if desired:

```powershell
pwsh.exe -File .\scripts\cz.ps1 commit
```

Stage only the intended files. Direct `git commit -m "type(scope): summary"` is also checked by the hook. Do not bypass it with `--no-verify`.

## 5. Open and merge a pull request

Push and create a PR from a clean topic branch with the local helper:

```powershell
moon run root:ado-pr '--' create
moon run root:ado-pr '--' status
moon run root:ado-pr '--' complete --sync-main
```

`status` and `complete` resolve the active PR for the current topic branch; both
also accept an explicit PR ID. Inspect validation with `status`, then run
`complete` only when merge is authorized. `complete` waits for current blocking
policies, refuses stale validation or conflicts, and verifies that `main`
points to the merge commit. `--sync-main` preflights a clean worktree and
fast-forwardable local `main` before the ADO merge; after pulling, it confirms
the fetched SHA and clean worktree. Treat the successful helper output as final
local proof; don't run a duplicate `git status` or `git log` unless subsequent
local actions occurred. Without that option, use
`moon run root:ado-pr '--' sync-main` separately. See the
[ADO PR workflow and credential boundary](azure-devops-mcp.myst.md#azure-devops-pr-workflow).

When merge is already authorized and a review pause is unnecessary, the
one-shot `moon run root:ado-pr '--' ship` command creates/reuses the PR, waits for
current policies, merges, and syncs `main`. Invocation authorizes the merge;
use the review-first commands above when inspection is needed.

## 6. Make releases deliberately

`cz.yaml` holds the project version and sets `update_changelog_on_bump: false`. Commitizen bump selects the version and creates the version commit and tag; git-cliff generates release notes in `docs/CHANGELOG.myst.md` from Conventional Commits and available tags. Preview the bump with:

```powershell
pwsh.exe -File .\scripts\cz.ps1 bump --dry-run --yes
```

The release sequence, including baseline-tag setup and post-merge tag publishing, is documented in the [full release procedure](../README.md#changelog-and-versions). In brief, preview the bump, run it on an approved release branch, then generate and review checked-in changelog notes with `pwsh.exe -File .\scripts\cliff.ps1` for the PR. The trusted `main` pipeline validates and publishes an artifact for its `main` checkout and available tags; this is not the release-branch snapshot or a replacement for checked-in notes through the approved PR workflow. Before the first release, establish and publish a baseline tag matching the configured `cz.yaml` version. A normal bump requires at least one eligible conventional commit after that tag; if `HEAD` is at the baseline, `[NO_COMMITS_FOUND]` means no release was produced. Do not use `--allow-no-commit` unless a version-only release is intended.
