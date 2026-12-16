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

This guide supplements the repository-wide [agent instructions](../../AGENTS.md) and the nearest `AGENTS.md` for the area being changed. See the [human workflow](human-workflow.myst.md) for interactive workstation and pull-request operations.

```{warning} Preserve the supplied worktree
Treat pre-existing staged, modified, and untracked files as user-owned. Do not reset, clean, stash, overwrite, or include them unless the task explicitly requires it.
```

## 1. Orient before editing

- Read the root `AGENTS.md` and any closer `AGENTS.md`; inspect the relevant manifest and existing implementation pattern.
- Confirm the task boundary and intended files. Check branch and per-path worktree state with `git status --short --branch` before actions that could move or rewrite work.
- For explicitly PR-bound work, use or establish a topic branch before editing or committing. If the supplied checkout is `main`, establish a topic branch only as part of that requested PR workflow; do not make PR-bound commits on `main` or push directly to it. Preserve the supplied worktree.
- For Azure DevOps PR/merge tasks, read the [local ADO workflow and credential guide](../azure-devops/azure-devops-mcp.myst.md#azure-devops-pr-workflow) first and use `moon run root:ado-pr` for PR operations. The standard PR path uses `.env` plus the pinned local TLS certificate; the MCP does not expose PR writes.
- Optional repository orientation: see [Git tooling](git-tooling.myst.md) for the assessed read-only Git Extras commands and their limits. Do not switch branches or create worktrees unless the requested task requires it.

### Optional Codemap MCP orientation

Use Codemap when it answers a concrete repository-navigation question; it is not a required startup step or a replacement for inspecting source and tests.

- To locate an unfamiliar symbol or concept, use `mcp__codemap_find` with the project root and query. Its ranking is lexical; for free-text symptoms, also use source search, then inspect the candidate files.
- Before a consequential edit, use `mcp__codemap_get_file_context` on the target to see imports, importers, and hub status. Verify relevant callers and tests with normal language-aware tools. For cross-module relationships, `mcp__codemap_get_topology` provides manifest-derived module context; it does not replace file-level dependency context.
- If recent editing activity matters and a watch is already active, `mcp__codemap_get_working_set` can provide context. For an actual agent handoff, `mcp__codemap_get_handoff` provides a layered snapshot; do not persist it unless requested. Do not start a watcher just for routine orientation.
- Treat results as navigation aids, not authoritative or exhaustive evidence. The current `.codemap/config.json` restricts indexed extensions and excludes `fixtures`; verify material findings against current source and tests. If Codemap is unavailable or coverage is insufficient, fall back to the repository’s normal source-search and inspection workflow; do not install or reconfigure it just to continue.
- These tools belong to the external Codemap MCP executable configured in `.mcp.json`; they are distinct from this application’s `/codemap/*` API. The MCP configuration contains machine-specific paths and is not a portable setup guarantee.

## 2. Make a scoped change

- Change the root cause and directly affected callers. Keep unrelated cleanup out of the task.
- Use the environment named by the relevant instructions: `api/.venv` for API/retrieval work and `bench/.venv` for evaluation work. Prefer the repository's existing `uv` commands; do not globally install project dependencies.
- For active authored documentation, use `*.myst.md` and follow [the migration plan](../research/documentation-compiler-spike-plan.myst.md). Keep agent-router `AGENTS.md` files as plain Markdown. The migration scope excludes `docs/scratchpad/`.
- When documentation changes affect generated indexes, run `moon run docs:generate-llms`; do not hand-edit generated output.
- For the separate repository OpenWiki wiki, follow the [OpenWiki workflow](../tooling/openwiki-workflow.myst.md) for its ADO-side regeneration lifecycle and current GitHub automation boundary.

The root `AGENTS.md` remains plain Markdown and is excluded from the MyST site. Its standard heading-fragment links trigger MyST's advisory about implicit targets; adding MyST-only `(label)=` anchors would make those markers visible to CommonMark readers. Use explicit labels for headings in authored `.myst.md` pages.

Generated documentation is rendered from the files present in the working tree. The LLM indexer excludes `docs/scratchpad/**`; an untracked or unrelated Markdown file under another included `docs/` path can still enter `llms.txt` and `llms-full.txt` even when it is outside the commit, so CI may see a different source set. Generate after establishing the intended source set, and validate against a clean committed tree when unrelated documentation is present.

## 3. Verify the affected behavior

Run the narrowest check that covers the change and its callers. The documentation contract suite is `moon run root:docs`; it runs the router-size, generated-doc freshness, strict MyST/link, and documentation-hygiene checks. Generation stays a separate explicit task and is not part of verification.

For code changes, run the focused test and static-check commands for the affected subsystem and callers. Fix failures caused by the change; identify unrelated existing failures rather than hiding them.

## 4. Commit and report

Use a Conventional Commit subject `type(scope): summary`. The scope names the affected subsystem, not the agent; keep scopes useful but open-ended. The local `commit-msg` hook and PR Build Validation check messages. If a commit is explicitly requested, use a non-interactive command such as:

```powershell
git commit -m "docs(agents): clarify verification workflow"
```

Never bypass the hook with `--no-verify`. Do not commit, push, merge, or release unless requested. `cz.yaml` holds the version; `cz bump` selects it and creates the version commit and tag. It does not generate changelog notes: run `pwsh.exe -File .\scripts\cliff.ps1` to create `docs/CHANGELOG.myst.md` from Conventional Commits and tags using `cliff.toml`. See the [release procedure](../../README.md#changelog-and-versions) for the exact sequence. A release baseline tag matching `cz.yaml` must exist before the first bump, and a normal bump requires an eligible conventional commit after that tag. `NO_COMMITS_FOUND` means no bump was made; do not use `--allow-no-commit` unless a version-only release was explicitly requested.

### Azure DevOps pull request workflow

For this repository's on-premises Azure DevOps Server, use the local
[PR helper](../azure-devops/azure-devops-mcp.myst.md#azure-devops-pr-workflow):

```powershell
moon run root:ado-pr '--' create
moon run root:ado-pr '--' status
moon run root:ado-pr '--' complete --sync-main
```

Quote the separator as `'--'` in PowerShell; otherwise PowerShell consumes it as
the end-of-parameters token before npm's `moon.ps1` shim sees it. The quoted form
also works with a native `moon.exe`.

`create` requires a clean topic branch and creates or reuses its PR. `status`
and `complete` resolve the active PR from the current topic branch and also
accept explicit IDs. Inspect with `status`; `complete --sync-main` is the
explicit merge action and, after current policies pass, syncs local `main`.
See the linked guide for its fast-forward preflight and success contract. Do
not run push, complete, or sync commands unless the task authorizes them.

When merge is already authorized and a review pause is unnecessary,
`moon run root:ado-pr '--' ship` combines PR create/reuse, policy-gated completion,
and verified main sync. Use the review-first sequence above when inspection is
needed; invoking `ship` itself authorizes the merge.

Report the changed paths, checks actually run and their results, plus any pre-existing failures or user-owned changes left untouched. See [commit and release conventions](../../README.md#commit-messages).
