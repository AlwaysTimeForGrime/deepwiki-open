---
title: "Agent Workflow"
description: "A safe, verifiable workflow for agents changing code and documentation in this repository."
keywords:
  - agents
  - workflow
  - verification
  - commits
---
(agent-workflow)=
# Agent workflow

This guide supplements the repository-wide [agent instructions](../AGENTS.md) and the nearest `AGENTS.md` for the area being changed. See the [human workflow](human-workflow.myst.md) for interactive workstation and pull-request operations.

```{warning} Preserve the supplied worktree
Treat pre-existing staged, modified, and untracked files as user-owned. Do not reset, clean, stash, overwrite, or include them unless the task explicitly requires it.
```

## 1. Orient before editing

- Read the root `AGENTS.md` and any closer `AGENTS.md`; inspect the relevant manifest and existing implementation pattern.
- Confirm the task boundary and the intended files. Check branch and worktree state before taking actions that could move or rewrite work.
- Use the supplied branch/worktree. Do not switch branches, create worktrees, push, or merge without direction.

## 2. Make a scoped change

- Change the root cause and directly affected callers. Keep unrelated cleanup out of the task.
- Use the environment named by the relevant instructions: `api/.venv` for API/retrieval work and `bench/.venv` for evaluation work. Prefer the repository's existing `uv` commands; do not globally install project dependencies.
- For active authored documentation, use `*.myst.md` and follow [the migration plan](documentation-compiler-spike-plan.myst.md). Keep agent-router `AGENTS.md` files as plain Markdown. The migration scope excludes `docs/archive/` and `docs/scratchpad/`.
- When documentation changes affect generated indexes, run `moon run docs:generate-llms`; do not hand-edit generated output.

## 3. Verify the affected behavior

Run the narrowest check that covers the change and its callers. The documentation contract suite is `moon run root:docs`; it runs the router-size, generated-doc freshness, strict MyST/link, and documentation-hygiene checks. Generation stays a separate explicit task and is not part of verification.

For code changes, run the focused test and static-check commands for the affected subsystem and callers. Fix failures caused by the change; identify unrelated existing failures rather than hiding them.

## 4. Commit and report

Use a Conventional Commit subject `type(scope): summary`. The scope names the affected subsystem, not the agent; keep scopes useful but open-ended. The local `commit-msg` hook and PR Build Validation check messages. If a commit is explicitly requested, use a non-interactive command such as:

```powershell
git commit -m "docs(agents): clarify verification workflow"
```

Never bypass the hook with `--no-verify`. Do not commit, push, merge, or release unless requested. `cz bump` changes the version and changelog and creates a commit and tag; a release baseline tag must exist before the first bump.

Report the changed paths, checks actually run and their results, plus any pre-existing failures or user-owned changes left untouched. See [commit and release conventions](../README.md#commit-messages).
