---
status: "Completed"
date: "2026-12-04"
scope: "Agent and human PR preparation"
---

# Plan: Prevent PR work from landing on local `main`

## Observed friction

The workflow commit was made while the checkout was on `main`. Publishing it then required a remote-only topic branch, fetch attempts, and manual local branch recovery. The human guide says to create a topic branch, but the agent guide does not make the pre-commit requirement and ADO entry point explicit enough to prevent this sequence.

## Decision

Make the branch precondition and ADO entry point explicit in both workflow guides. For a task that requests a PR, use a topic branch before editing or committing. If the supplied branch is `main`, establish a topic branch only as part of the explicitly requested PR workflow; never push directly to protected `main`. Read the repository's ADO workflow guide before choosing browser, MCP, or REST tooling.

## Scope

- Clarify branch-before-edit/commit guidance in `docs/agent-workflow.myst.md` and `docs/human-workflow.myst.md`.
- Point ADO tasks to `docs/azure-devops-mcp.myst.md` and `moon run root:ado-pr` as the supported local path.
- Preserve the supplied worktree and existing branch; no reset, rebase, or automatic branch rewrite.

## Execution steps

1. State the protected-main/topic-branch precondition before commit guidance in the agent workflow.
2. Make the human workflow explicitly place branch creation before edits and commits.
3. Link both guides to the ADO PR workflow and its credential boundary.
4. Regenerate included documentation indexes and run `moon run root:docs`.

## Acceptance criteria

- Both guides say PR-bound work is committed on a topic branch, not local `main`.
- ADO tasks direct contributors to the local Moon helper and its HTTPS/`.env` setup.
- No instruction authorizes direct pushes to `main` or changes unrelated to the requested branch.
- Generated documentation is fresh and the docs contract suite passes.

## Execution record

Completed. Agent and human guides now require a topic branch before PR-bound edits/commits and direct ADO PR work to the repository helper.

Verification: `moon run docs:generate-llms` succeeded; `moon run root:docs` passed, including 19 hygiene tests. The docs run reported 17 existing `langsmith` deprecation warnings.
