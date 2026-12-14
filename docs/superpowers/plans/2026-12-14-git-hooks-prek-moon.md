# Git Hooks: prek + moon Integration Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make prek the sole File/Text hook runner (`pre-commit`, `commit-msg`) and register it and moon as separate Git config hooks on Git ≥ 2.54, with moon running the cached unit-test tier at `pre-push`.

**Architecture:** Manual Git config hooks (`hook.prek-pre-commit`, `hook.prek-commit-msg`, `hook.moon-pre-push`) replace shim installers. prek keeps the fast staged checks and the MyST gate; moon keeps the task graph, cache, and test tiers. No `.git/hooks` writes, no `vcs.hooks`, no CI changes in this plan.

**Tech Stack:** Git 2.98 config hooks, prek 0.6.1 (`prek.toml`), moon 2.6.9, uv 0.13.x, PowerShell 7.7, pytest.

**Spec:** `docs/scratchpad/2026-12-14-git-tools-moon-prek-integration.md`

## Global Constraints

- **Git ≥ 2.54 is required.** Config hooks (`hook.<name>.event/command`) do not exist before it.
- **prek 0.6.1 is pinned.** The builtin hook implementations are part of this contract.
- **No `prek install`, no `moon sync vcs-hooks`, no `.git/hooks` shims.** Registration is explicit `git config --local`.
- **No CI/ADO changes.** Decision 6/12 are deferred; do not edit `azure-pipelines.yml` or workflows.
- **Windows first.** Commands run under `pwsh` 7.7; repo line endings are LF. `git config` values with spaces are passed as single-quoted PowerShell strings.
- **Do not touch unrelated working-tree changes** (`openwiki/**`, `.mcp.json`, `package*.json`, `azure-openwiki.yml`, `asd.ps1`, `scripts/ado_devops_mcp.ps1`).
- **Conventional commits** (`type(scope): summary`); no `--no-verify`.

## Review Focus

These are the input classes most likely to break a user; each is pinned by a step below.

1. **Empty test tier** — `pytest -m integration` exits 5 when nothing matches; the tier must still pass. (Task 2)
2. **pre-push receives args + stdin** — Git appends remote name/URL and pipes refs; moon must not see them. (Task 5 tests)
3. **commit-msg argument forwarding** — `cz check --commit-msg-file` needs Git's message path through `prek hook-impl … --`. (Task 6 verification)
4. **Windows quoting in `hook.*.command`** — values contain spaces and `--`; an incorrectly quoted command fails silently at commit time. (Task 6 `git hook run` checks)
5. **Moon cache invalidation after input tightening** — file groups must still hash every source change. (Task 7 double-run check)

---

### Task 1: Remove `bench-lock` dependencies

**Files:**
- Modify: `bench/moon.yml`
- Modify: `docs/moon.yml`

**Interfaces:**
- Consumes: nothing.
- Produces: `bench:tests` no longer depends on `root:bench-lock`; `docs:check-*` tasks no longer refresh the lock.

- [ ] **Step 1: Observe the unwanted dependency**

Run: `moon run bench:tests`
Expected: output includes `root:bench-lock | Resolved … packages`, proving the lock refresh runs before the cached test task.

- [ ] **Step 2: Remove the dependency**

In `bench/moon.yml`, delete:

```yaml
    deps:
      - root:bench-lock
```

In `docs/moon.yml`, delete the same two lines from `check-agents-size`, `check-generated`, `test-hygiene`, `validate-links`, and `sweep-stale`. Leave the `root:bench-lock` task itself in `moon.yml`; it becomes manual.

- [ ] **Step 3: Verify the refresh is gone and the manual task still works**

Run: `moon run bench:tests`
Expected: no `root:bench-lock` line; tests pass (or cache-hit).

Run: `moon run root:bench-lock`
Expected: `Resolved … packages`, exit 0.

- [ ] **Step 4: Commit**

```powershell
git add bench/moon.yml docs/moon.yml
git commit -m "refactor(moon): drop bench-lock deps from test and docs tasks"
```

---

### Task 2: Split tests into `test-unit` and `test-integration`

**Files:**
- Modify: `api/moon.yml`
- Modify: `bench/moon.yml`

**Interfaces:**
- Consumes: nothing.
- Produces: per-project tasks `test-unit`, `test-integration`, and the compatibility aggregator `tests` (deps on both). Existing `root:tests` keeps pointing at `api:tests` / `bench:tests`.

- [ ] **Step 1: Confirm the new task names do not exist yet**

Run: `moon run api:test-unit`
Expected: error that the task is not found.

- [ ] **Step 2: Rename and add tasks in `api/moon.yml`**

Rename the existing `tests:` task to `test-unit:`, keep its command unchanged except for the marker expression:

```yaml
      - -m
      - "not integration and not network and not slow"
```

Then add below it:

```yaml
  test-integration:
    command: noop
    options:
      cache: false
      runFromWorkspaceRoot: true

  tests:
    command: noop
    deps:
      - test-unit
      - test-integration
    options:
      cache: false
      runFromWorkspaceRoot: true
```

- [ ] **Step 3: Rename and add tasks in `bench/moon.yml`**

Rename `tests:` to `test-unit:` and keep the pytest command. Add the same `test-integration` (noop) and `tests` (aggregator) blocks as above. Change the marker expression to `-m "not slow"` on the bench `test-unit` task.

- [ ] **Step 4: Verify the tiers**

Run: `moon run api:test-unit`
Expected: 125 passed (or current count).

Run: `moon run bench:test-unit`
Expected: 304 passed, 1 skipped.

Run: `moon run api:test-integration`
Expected: no-op success, exit 0 (this is the empty-tier guard).

Run: `moon run root:tests`
Expected: both aggregators run, exit 0.

- [ ] **Step 5: Commit**

```powershell
git add api/moon.yml bench/moon.yml
git commit -m "refactor(moon): split test tasks into unit and integration tiers"
```

---

### Task 3: Migrate the prek config to `prek.toml`

**Files:**
- Create: `prek.toml`
- Delete: `.pre-commit-config.yaml`
- Modify: `moon.yml` (docs inputs)
- Modify: `docs/moon.yml` (`docs-contract` file group)
- Modify: `README.md`, `AGENTS.md`, `docs/agent-workflow.myst.md` where they name the YAML file

**Interfaces:**
- Consumes: nothing.
- Produces: `prek.toml` as the single prek config; all active references point at it.

- [ ] **Step 1: Confirm the target file is absent**

Run: `prek validate-config prek.toml`
Expected: failure that the config file does not exist.

- [ ] **Step 2: Convert, do not hand-write**

Run: `prek util yaml-to-toml .pre-commit-config.yaml`
Expected: `prek.toml` created with the same hooks.

Inspect it for: top-level `exclude`, `default_stages`, `repos` order, the `betterleaks`/`ruff` revs, and the `local` hooks. Do **not** change hook behavior in this task.

- [ ] **Step 3: Validate and run before deleting the YAML**

Run: `prek validate-config prek.toml`
Expected: valid.

Run: `prek run --all-files`
Expected: same pass/fail behavior as the YAML config.

- [ ] **Step 4: Delete the YAML and update references**

Delete `.pre-commit-config.yaml`.

Replace every active reference:

```powershell
rg -n "\.pre-commit-config\.yaml" --glob '!docs/archive/**' --glob '!docs/plans/**'
```

Update `moon.yml` docs inputs, `docs/moon.yml` `docs-contract`, and prose in `README.md` / `AGENTS.md` / `docs/agent-workflow.myst.md`. Do not rewrite historical files under `docs/archive/` or `docs/plans/`.

- [ ] **Step 5: Verify discovery and docs**

Run: `prek list`
Expected: hooks listed from `prek.toml`.

Run: `moon run root:docs`
Expected: exit 0.

- [ ] **Step 6: Commit**

```powershell
git add prek.toml .pre-commit-config.yaml moon.yml docs/moon.yml README.md AGENTS.md docs/agent-workflow.myst.md
git commit -m "chore(prek): migrate configuration to prek.toml"
```

---

### Task 4: Rewire prek hooks (builtins, staged typos, affected unit tests)

**Files:**
- Modify: `prek.toml`

**Interfaces:**
- Consumes: `:test-unit` from Task 2, `prek.toml` from Task 3.
- Produces: hook IDs `moon-affected-staged` (pre-commit) and existing `commitizen` (commit-msg); no `local-tests`; no pre-commit-hooks repo.

- [ ] **Step 1: Record the old hook list**

Run: `prek list`
Expected: includes `.:local-tests` and the remote `trailing-whitespace` etc.

- [ ] **Step 2: Replace the `pre-commit-hooks` repo with builtins**

Replace the `[[repos]]` block whose repo is `https://github.com/pre-commit/pre-commit-hooks` with:

```toml
[[repos]]
repo = "builtin"
hooks = [
  { id = "trailing-whitespace", args = ["--markdown-linebreak-ext=md"], exclude = '^docs/llms-full\.txt$' },
  { id = "end-of-file-fixer" },
  { id = "mixed-line-ending", args = ["--fix=lf"] },
  { id = "check-merge-conflict" },
  { id = "check-case-conflict" },
  { id = "check-added-large-files", args = ["--maxkb=1024"] },
  { id = "check-yaml", args = ["--disallow-unknown-tags"] },
  { id = "check-toml" },
  { id = "check-json", exclude = '^\.vscode/' },
  { id = "detect-private-key" },
]
```

- [ ] **Step 3: Make typos file-scoped and drop `local-tests`**

If the converter emitted the local hooks as one inline `hooks = [ … ]` array, convert them to `[[repos.hooks]]` tables first; prek accepts both, and the table form is editable.

In the `local` repo hooks, change `typos` to:

```toml
[[repos.hooks]]
id = "typos"
name = "typos (source spellcheck)"
entry = "typos"
language = "system"
```

Delete the `local-tests` hook entry entirely.

- [ ] **Step 4: Add the affected unit-test hook**

Append to the `local` repo:

```toml
[[repos.hooks]]
id = "moon-affected-staged"
name = "moon affected unit tests (staged)"
entry = "moon"
args = ["run", ":test-unit", "--affected", "--status=staged"]
language = "system"
pass_filenames = false
always_run = true
stages = ["pre-commit"]
```

Also remove `default_install_hook_types` (inert with manual registration) and confirm
`default_stages = ["pre-commit"]` remains, so the new hook cannot leak into
`commit-msg`.

Leave `deptry`, `myst-docs`, `agents-md-size`, `llms-generate`, `generated-docs`, `actionlint`, `pinact`, and `commitizen` unchanged.

- [ ] **Step 5: Verify the new plan and the empty-stage behavior**

Run: `prek validate-config prek.toml`
Expected: valid.

Run: `prek run --all-files --dry-run`
Expected: no `local-tests`; `moon-affected-staged` present.

Run: `prek run --stage commit-msg --dry-run`
Expected: only `commitizen` is listed (the stage leak guard).

Run: `prek run --all-files`
Expected: exit 0. With no staged files, `moon-affected-staged` skips (moon affected sees nothing) without failing.

- [ ] **Step 6: Commit**

```powershell
git add prek.toml
git commit -m "refactor(prek): use builtins, staged typos, and affected unit tests"
```

---

### Task 5: Add the pre-push wrapper with tests

**Files:**
- Create: `scripts/moon_pre_push.py`
- Test: `tests/test_moon_pre_push.py`

**Interfaces:**
- Consumes: `moon run :test-unit` (Task 2).
- Produces:
  - `build_command() -> list[str]`
  - `main(argv: list[str] | None = None, stdin: TextIO | None = None, run: Callable[..., subprocess.CompletedProcess] = subprocess.run) -> int`

- [ ] **Step 1: Write the failing tests**

Create `tests/test_moon_pre_push.py`:

```python
from __future__ import annotations

import io
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import moon_pre_push


def test_build_command_targets_unit_tier() -> None:
    assert moon_pre_push.build_command() == ["moon", "run", ":test-unit"]


def test_main_drains_stdin_and_ignores_push_args() -> None:
    stdin = io.StringIO("refs/heads/main abc refs/heads/main def\n")
    calls: list[list[str]] = []

    def fake_run(command: list[str], check: bool = False) -> subprocess.CompletedProcess:
        calls.append(command)
        return subprocess.CompletedProcess(command, 0)

    assert moon_pre_push.main(argv=["origin", "url"], stdin=stdin, run=fake_run) == 0
    assert calls == [["moon", "run", ":test-unit"]]
    assert stdin.read() == ""


def test_main_propagates_failure() -> None:
    stdin = io.StringIO("")

    def fake_run(command: list[str], check: bool = False) -> subprocess.CompletedProcess:
        return subprocess.CompletedProcess(command, 2)

    assert moon_pre_push.main(stdin=stdin, run=fake_run) == 2
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `api/.venv/Scripts/python.exe -m pytest tests/test_moon_pre_push.py -q`
Expected: `ModuleNotFoundError: No module named 'moon_pre_push'`.

- [ ] **Step 3: Implement `scripts/moon_pre_push.py`**

```python
"""Run the moon unit tier from Git's pre-push hook."""

from __future__ import annotations

import subprocess
import sys
from collections.abc import Callable
from typing import TextIO


def build_command() -> list[str]:
    return ["moon", "run", ":test-unit"]


def main(
    argv: list[str] | None = None,
    stdin: TextIO | None = None,
    run: Callable[..., subprocess.CompletedProcess] = subprocess.run,
) -> int:
    # Git appends the remote name/URL and pipes refs; drain both so moon
    # does not receive them as arguments or see a blocked stdin.
    (stdin or sys.stdin).read()
    return run(build_command(), check=False).returncode


if __name__ == "__main__":
    raise SystemExit(main())
```

`argv` is intentionally unused: the pre-push arguments are not part of the cache-driven decision.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `api/.venv/Scripts/python.exe -m pytest tests/test_moon_pre_push.py -q`
Expected: 3 passed.

- [ ] **Step 5: Commit**

```powershell
git add scripts/moon_pre_push.py tests/test_moon_pre_push.py
git commit -m "feat(hooks): add moon pre-push wrapper"
```

---

### Task 6: Add the hook bootstrap and register both tools

**Files:**
- Create: `scripts/install_git_hooks.ps1`
- Modify: `moon.yml` (new `root:install-hooks` task)
- Modify: `README.md` (bootstrap instructions)

**Interfaces:**
- Consumes: `scripts/moon_pre_push.py`, prek 0.6.1, Git ≥ 2.54.
- Produces: local Git config entries `hook.prek-pre-commit`, `hook.prek-commit-msg`, `hook.moon-pre-push`; task `root:install-hooks`.

- [ ] **Step 1: Confirm no hooks are registered**

Run: `git hook list --show-scope pre-commit`
Expected: warning + exit 1 (`no hooks found`).

- [ ] **Step 2: Create `scripts/install_git_hooks.ps1`**

```powershell
$PSNativeCommandArgumentPassing = 'Standard'
$PSNativeCommandUseErrorActionPreference = $true
$ErrorActionPreference = 'Stop'
$PSApplicationOutputEncoding = [System.Text.Encoding]::UTF8

foreach ($tool in 'git', 'prek', 'uv', 'moon', 'cz', 'typos', 'deptry', 'myst', 'actionlint', 'pinact') {
    if (-not (Get-Command $tool -ErrorAction SilentlyContinue)) {
        throw "$tool is not on PATH; install it before enabling hooks."
    }
}

$version = (git --version) -replace '^git version ', ''
if ($version -notmatch '^(\d+)\.(\d+)') { throw "Cannot parse git version: $version" }
if ([int]$Matches[1] -lt 2 -or ([int]$Matches[1] -eq 2 -and [int]$Matches[2] -lt 54)) {
    throw "Git >= 2.54 is required for config-based hooks (found $version)."
}

$prek = (prek --version) -replace '^prek ', ''
if ($prek -notmatch '^0\.6\.1(\s|$)') {
    throw "prek 0.6.1 is required (found $prek). Install with: uv tool install prek==0.6.1"
}

git config --local hook.prek-pre-commit.event pre-commit
git config --local hook.prek-pre-commit.command 'prek hook-impl --hook-type pre-commit --skip-on-missing-config --'
git config --local hook.prek-commit-msg.event commit-msg
git config --local hook.prek-commit-msg.command 'prek hook-impl --hook-type commit-msg --skip-on-missing-config --'
git config --local hook.moon-pre-push.event pre-push
git config --local hook.moon-pre-push.command 'uv run --no-project python scripts/moon_pre_push.py'

git hook list --show-scope pre-commit
git hook list --show-scope commit-msg
git hook list --show-scope pre-push
```

- [ ] **Step 3: Add the `root:install-hooks` task**

In `moon.yml`, add:

```yaml
  install-hooks:
    command: pwsh
    args:
      - -NoLogo
      - -NoProfile
      - -NonInteractive
      - -File
      - scripts/install_git_hooks.ps1
    options:
      cache: false
      runInCI: false
      runFromWorkspaceRoot: true
```

- [ ] **Step 4: Run the bootstrap**

Run: `moon run root:install-hooks`
Expected: three `git hook list` outputs containing the `prek-*` and `moon-pre-push` entries.

Run: `git config --local --get-regexp '^hook\.'`
Expected: six keys (event/command pairs).

- [ ] **Step 5: Verify argument forwarding end to end**

Run: `git hook run commit-msg -- <temp-message-file>` using a file containing a valid Conventional Commit (for example a temp file with `feat: verify hook`).
Expected: `cz check` passes.

Run: `git hook run pre-commit`
Expected: prek hooks run; exit 0.

- [ ] **Step 6: Commit**

```powershell
git add scripts/install_git_hooks.ps1 moon.yml README.md
git commit -m "feat(hooks): add config-based hook bootstrap"
```

---

### Task 7: Remove `vcs.hooks` and tighten moon inputs

**Files:**
- Modify: `.moon/workspace.yml`
- Modify: `api/moon.yml`
- Modify: `bench/moon.yml`

**Interfaces:**
- Consumes: the task names from Task 2.
- Produces: no `vcs.hooks`; `fileGroups.sources` in api/bench; test-task inputs use `@group(sources)`.

- [ ] **Step 1: Confirm `vcs.hooks` is still present**

Run: `rg -n "vcs:|hooks:" .moon/workspace.yml`
Expected: the `pre-commit` hook definition is listed.

- [ ] **Step 2: Remove the moon hook definition**

In `.moon/workspace.yml`, keep `defaultBranch` and `provider`, and delete the entire `hooks:` mapping. Leave a comment: `# hooks are registered in Git config by root:install-hooks`.

- [ ] **Step 3: Add file groups and tighten test inputs**

In `api/moon.yml`, add before `tasks:`:

```yaml
fileGroups:
  sources:
    - 'chat/**/*.py'
    - 'clients/**/*.py'
    - 'config/**/*.py'
    - 'rag/**/*.py'
    - 'routers/**/*.py'
    - 'schemas/**/*.py'
    - 'services/**/*.py'
    - '*.py'
```

In the `test-unit` inputs, replace `'**/*.py'` with `'@group(sources)'`.

In `bench/moon.yml`, add:

```yaml
fileGroups:
  sources:
    - 'deepwiki_bench/**/*.py'
    - 'deepwiki_bench_cli/**/*.py'
    - 'tests/**/*.py'
```

and replace `'**/*.py'` in the `test-unit` inputs with `'@group(sources)'`.

- [ ] **Step 4: Verify cache behavior and the full graph**

Run: `moon run api:test-unit`
Expected: runs and passes.

Run: `moon run api:test-unit`
Expected: `cached` (no execution).

Run: `moon run root:local-checks`
Expected: exit 0.

- [ ] **Step 5: Commit**

```powershell
git add .moon/workspace.yml api/moon.yml bench/moon.yml
git commit -m "refactor(moon): remove vcs hooks and tighten test inputs"
```

---

### Task 8: Document the hook ownership and commands

**Files:**
- Modify: `README.md`
- Modify: `AGENTS.md`
- Modify: `docs/agent-workflow.myst.md` if it references test commands or hooks

**Interfaces:**
- Consumes: all names from Tasks 1–7.
- Produces: one documented bootstrap path and accurate test commands.

- [ ] **Step 1: Find stale references**

Run:

```powershell
rg -n "pre-commit-config|root:api-tests|root:bench-tests|moon run root:tests|vcs\.hooks|moon sync" README.md AGENTS.md docs/agent-workflow.myst.md
```

- [ ] **Step 2: Update the docs**

Add a short "Git hooks" section to `README.md`:

- `moon run root:install-hooks` once per clone;
- Git ≥ 2.54 requirement;
- prek owns `pre-commit`/`commit-msg`, moon owns `pre-push`;
- `git hook list --show-scope pre-commit` to inspect;
- `git config --local hook.moon-pre-push.enabled false` to disable one tool;
- per-worktree override requires `extensions.worktreeConfig` and `--worktree`.

Replace stale test commands with the tier names (`api:test-unit`, `bench:test-unit`, `root:tests`). Remove references to `root:api-tests`/`root:bench-tests` if they remain.

- [ ] **Step 3: Verify docs build and links**

Run: `moon run root:docs`
Expected: exit 0.

Run: `prek run --all-files`
Expected: exit 0 (docs hooks regenerate/check generated files).

- [ ] **Step 4: Commit**

```powershell
git add README.md AGENTS.md docs/agent-workflow.myst.md
git commit -m "docs: document prek and moon hook ownership"
```

---

### Task 9: Final verification

**Files:** none (verification only; commit only if a fix is needed).

- [ ] **Step 1: Validate config and hooks**

```powershell
prek validate-config prek.toml
prek run --all-files
git hook list --show-scope pre-commit
git hook list --show-scope commit-msg
git hook list --show-scope pre-push
```

Expected: config valid, hooks pass, all three events list their entries.

- [ ] **Step 2: Exercise each registered hook**

```powershell
git hook run pre-commit
git hook run pre-push
```

Expected: pre-commit runs the prek chain; pre-push runs `moon run :test-unit` (cache hit or pass).

- [ ] **Step 3: Confirm no shims were written**

```powershell
Get-ChildItem .git/hooks -File | Where-Object { $_.Name -notlike '*.sample' }
Test-Path .moon/hooks
```

Expected: no output; `False`.

- [ ] **Step 4: Full local gate**

```powershell
moon run root:tests
moon run root:local-checks
```

Expected: exit 0.

- [ ] **Step 5: Commit any verification fixes**

Only if the previous steps required edits. Stage only the files you changed;
never `git add -A`, because the working tree contains unrelated changes.

```powershell
git add <changed-files>
git commit -m "chore(hooks): fix verification findings"
```
