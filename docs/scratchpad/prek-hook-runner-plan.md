---
status: "Completed"
date: "2026-12-07"
scope: "Switch the Git hook runner from pre-commit/lefthook to prek"
---

# Switch to prek Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make prek the repository's documented and installed Git hook runner while keeping `.pre-commit-config.yaml` as the source of truth.

**Architecture:** Keep the existing pre-commit-compatible YAML and install prek for both the `pre-commit` and `commit-msg` stages. Remove the redundant lefthook fan-out, update the setup docs and config comments, then validate with prek and the docs task.

**Tech Stack:** prek 0.6.1, pre-commit-compatible YAML, PowerShell, Moon, MyST.

**Spec:** `docs/scratchpad/prek-hook-runner-design.md`

## Execution record

Completed 2026-12-07. Commit `a0ccd7e` (`build(hooks): switch hook runner to prek`)
was pushed to `origin/hygiene.new`; ADO PR #41 targets `main`. The user authorized
the commit and PR after the implementation and validation ran, superseding the
plan's earlier no-commit constraint.

Verification:

- `prek list`: 17 hooks, including `commitizen`.
- `prek run --files README.md .pre-commit-config.yaml`: passed all applicable
  hooks, including the always-run documentation checks.
- `moon run root:docs`: passed (20 docs-hygiene tests, strict MyST build/link
  check).
- `prek install --scope repo -t pre-commit -t commit-msg`: registered both stages
  in Git config.

Deviations and rulings:

- `prek run --all-files` was attempted and auto-fixed 19 unrelated files; it
  exposed pre-existing `dprint.json` duplicate-key and ruff-format drift. The
  auto-fixes were restored and only the changed files were validated.
- The old shared pre-commit `commit-msg` shim blocked installation; it was backed
  up and removed, then prek was installed at repo scope.
- PowerShell did not forward the `--` separator to Moon for PR creation;
  `cmd /c "moon run root:ado-pr -- create"` was used instead.

## Global Constraints

- Do not commit, push, merge, or tag unless the user requests it.
- Do not change hook IDs, stages, args, or the `.pre-commit-config.yaml` filename.
- Use `prek`, not `pre-commit`, for runner commands in the local setup path.
- Delete `lefthook.yml` and `scripts/repro_lefthook_hooks.py` together.
- Windows PowerShell; Git is 2.56.1, so prek registers hooks in Git config rather than `.git/hooks`.
- Do not hand-edit generated docs. `docs/llms-full.txt` is built from `docs/`, not README, so this change should not require regeneration.

## Review Focus

- prek selects all 17 hooks, including `commitizen` at the `commit-msg` stage.
- A dirty worktree is preserved after `prek run --all-files`; only legitimate hook fixes may change files.
- Both Git hook stages are registered, not just `pre-commit`.
- `.pre-commit-config.yaml` hook content is unchanged; only its header comments change.
- `moon run root:docs` still passes.

---

### Task 1: Update setup docs and config header

**Files:**
- Modify: `README.md:151-158`
- Modify: `.pre-commit-config.yaml:1-8`

**Interfaces:**
- Consumes: existing run instructions and the current pre-commit config header.
- Produces: prek-based setup instructions and a prek-based header.

- [x] **Step 1: Replace the README tool-install block**

Replace the current block with:

```powershell
winget install git-cliff
uv tool install "commitizen==4.20.1"
uv tool install prek
prek install -t pre-commit -t commit-msg
prek run --all-files
```

Change the lead-in sentence from "Install the tools and hook once per clone" to
"Install the tools and hooks once per clone".

- [x] **Step 2: Replace the `.pre-commit-config.yaml` header**

Use this header:

```yaml
# Hook runner: prek (pre-commit-compatible configuration)
#
# Setup:
#   uv tool install prek
#   prek install -t pre-commit -t commit-msg
#   prek run --all-files
#
# Update pinned versions later with:  prek update
```

Leave every hook definition below the header unchanged.

- [x] **Step 3: Verify the stale setup commands are gone**

Run:

```powershell
rg -n "pre-commit install|uv tool install pre-commit" README.md .pre-commit-config.yaml
```

Expected: no matches.

- [x] **Step 4: Verify prek still reads the config**

Run:

```powershell
prek list
```

Expected: 17 hook lines, including `.:commitizen`.

- [x] **Step 5: Review the diff without committing**

Run:

```powershell
git diff -- README.md .pre-commit-config.yaml
```

Expected: only the setup block and header comments changed.

---

### Task 2: Retire the lefthook fan-out

**Files:**
- Delete: `lefthook.yml`
- Delete: `scripts/repro_lefthook_hooks.py`

**Interfaces:**
- Consumes: the prek-based runner established in Task 1.
- Produces: one hook runner with no lefthook dependency.

- [x] **Step 1: Delete both lefthook files**

```powershell
Remove-Item -LiteralPath lefthook.yml -Force
Remove-Item -LiteralPath scripts/repro_lefthook_hooks.py -Force
```

- [x] **Step 2: Verify the files are gone**

```powershell
Test-Path lefthook.yml
Test-Path scripts/repro_lefthook_hooks.py
```

Expected: `False` for both.

- [x] **Step 3: Verify no lefthook references remain in the active setup path**

```powershell
rg -n "lefthook" README.md .pre-commit-config.yaml scripts
```

Expected: no matches.

- [x] **Step 4: Verify the hook list is unchanged**

```powershell
prek list
```

Expected: the same 17 hooks as Task 1.

---

### Task 3: Validate the hooks and docs

**Files:**
- Test: repository hook suite and `moon run root:docs`
- No file edits expected beyond hook auto-fixes

**Interfaces:**
- Consumes: the prek runner and the unchanged hook definitions.
- Produces: evidence that the suite runs and the docs contract still passes.

- [x] **Step 1: Record the worktree state**

```powershell
git status --porcelain
```

Keep this output for comparison after the hook run.

- [x] **Step 2: Confirm the pre-commit-stage hook selection**

```powershell
prek run --all-files --dry-run
```

Expected: 16 hooks; `commitizen` is absent because it is `commit-msg`-only.

- [x] **Step 3: Run the full hook suite**

```powershell
prek run --all-files
```

Expected: exit code 0. If an auto-fixer changes files, inspect the diff; do not
revert legitimate fixes.

> **Executed:** the all-files run hit the pre-existing `dprint.json`
> duplicate-key and ruff-format drift; the 19 unrelated auto-fixes were restored
> and the changed files were validated instead. See the execution record.

- [x] **Step 4: Run the documentation contract**

```powershell
moon run root:docs
```

Expected: exit code 0.

- [x] **Step 5: Confirm the worktree delta is expected**

```powershell
git status --porcelain
```

Expected: README, `.pre-commit-config.yaml`, the two deleted lefthook files, the
new design/plan docs, and any legitimate auto-fixes. No unrelated churn.

---

### Task 4: Install the local Git hooks

**Files:**
- Local Git config only; no tracked files
- Fallback: `.git/hooks/pre-commit`, `.git/hooks/commit-msg` on Git < 2.54

**Interfaces:**
- Consumes: the prek binary and the config from Task 1.
- Produces: both hook stages registered for this checkout.

- [x] **Step 1: Install both hook types**

```powershell
prek install -t pre-commit -t commit-msg
```

Expected: `Registered \`pre-commit\` and \`commit-msg\` for this repository`.

> **Executed:** the first attempt was blocked by the old shared pre-commit
> `commit-msg` shim. It was backed up and removed, then prek was installed with
> `--scope repo`. See the execution record.

- [x] **Step 2: Verify Git-config registration**

```powershell
git config --local --get-regexp '^hook\.'
```

Expected: entries for `pre-commit` and `commit-msg` whose command launches
`prek`. On an older Git, instead verify that both `.git/hooks` shims exist and
reference `prek`.

- [x] **Step 3: Verify the commit-msg hook is selectable**

```powershell
prek list --hook-stage commit-msg
```

Expected: `.:commitizen`.

- [x] **Step 4: Confirm local hook registration is not tracked**

```powershell
git status --porcelain
```

Expected: no `.git/hooks` or Git config files appear.

---

### Task 5: Final audit

**Files:**
- No edits

**Interfaces:**
- Consumes: Tasks 1-4.
- Produces: a clean, reviewable diff and verified local hook state.

- [x] **Step 1: Confirm the old setup path is gone**

```powershell
rg -n "pre-commit install|uv tool install pre-commit|lefthook" README.md .pre-commit-config.yaml scripts
```

Expected: no matches.

- [x] **Step 2: Confirm the final hook inventory**

```powershell
prek list
prek list --hook-stage commit-msg
```

Expected: 17 total hooks; `commitizen` in the commit-msg list.

- [x] **Step 3: Review the final diff**

```powershell
git diff --stat
git diff -- README.md .pre-commit-config.yaml
```

Expected: exactly the intended docs/config changes and deletions; no commit is
created.
