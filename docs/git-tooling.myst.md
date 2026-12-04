---
title: "Git tooling"
description: "Assessed Git Extras and Git Toolbelt utilities for safe repository workflows."
keywords:
  - git
  - tooling
  - git-extras
  - git-toolbelt
---
(git-tooling)=
# Git tooling for repository work

This guide records which installed Git helpers add value to this repository's agent workflow. They are optional conveniences, not dependencies of the project or correctness contracts.

## Inventory and availability

The inspected `C:\Program Files\Git\mingw64\bin` directory contained 80 `git-*` executable entries (79 shell scripts and one Windows executable). `git extras --version` reported 7.2.0. The local `git extras --help` lookup fails because its man page is missing; use the upstream [Git Extras command catalog](https://github.com/tj/git-extras/blob/main/Commands.md) for descriptions.

The separate [`nvie/git-toolbelt`](https://github.com/nvie/git-toolbelt) command set was not present in that directory or discoverable in the Git Bash `PATH` used for this review. Distinctive commands such as `git-current-branch`, `git-modified-since`, `git-diff-since`, `git-cleanup`, and `git-fixup` were unavailable. `git-root`, `git-local-commits`, and `git-wip` do exist, but are Git Extras commands here; their presence does not mean Toolbelt is installed. No repository workflow depends on Toolbelt.

The inventory covered every `git-*` entry, checked file types, and screened command sources for common repository, filesystem, and network side effects. Only read-only candidates were executed; mutating, networked, interactive, and credential-facing helpers were not run against the supplied worktree.

## Useful optional commands

### Repository orientation

```bash
git status --short --branch
git summary --output-style oneline
```

`git summary` adds repository age, activity, commit count, branch, and an aggregate uncommitted-change count. It does not identify changed paths. Treat `git status` and `git diff` as authoritative; the summary is a quick orientation line only.

### Inspect commits not on the configured upstream

Use this only when a push is explicitly requested:

```bash
git status --short --branch
git local-commits
```

`git local-commits` lists `@{upstream}..@`; it does not push. It requires an upstream branch. The standard Git equivalent is `git log --oneline '@{upstream}..HEAD'`.

### Explore per-file commit activity

```bash
git effort --above 5 -- --since='6 months ago'
```

This reports commit counts and active days per tracked file. Use it as a historical scoping clue when exploring an unfamiliar area, not as a measure of correctness, dependency importance, or test coverage. It runs history queries per file and is not a routine check.

## Commands not standardized

The remaining entries were reviewed but do not improve the default loop enough to make them workflow requirements. Read-only reports such as `git root`, `git delta`, `git missing`, `git brv`, and `git show-tree` overlap with `git rev-parse`, `git diff`, `git log`, and `git branch`. `git info` is especially unsuitable for sharing: its default output includes `.git/config`, including remote URLs and user identity settings.

Other helpers change files, the index, branches, tags, history, remotes, or working-tree state; open browsers or invoke network/credential flows; or provide interactive/bulk operations. Examples include `git clear`, `git delete-*`, `git force-clone`, `git merge-into`, `git obliterate`, `git rebase-patch`, `git release`, `git reset-file`, `git sync`, `git undo`, `git wip`, `git unwip`, `git bulk`, and `git repl`. Do not use these as routine agent steps. Check their behavior and obtain explicit task authorization before a command that mutates repository or external state.
