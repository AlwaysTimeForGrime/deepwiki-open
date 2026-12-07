# Switch the hook runner from pre-commit/lefthook to prek

- **Date:** 2026-12-07
- **Status:** Approved (scope)
- **Owner:** repository maintainers

## Why

`prek` is a drop-in replacement for `pre-commit`, built in Rust. Two properties
make it a better fit for this repository's agent-heavy workflow:

1. It removes the Python `pre-commit` runner from the commit path, so hook
   startup is much faster.
2. When the worktree is dirty, it snapshots the dirty state as a patch, runs the
   hooks, then reverses the patch. That is safer than stashing when auto-fixers
   such as ruff, trailing-whitespace, or end-of-file-fixer touch files that also
   have unstaged edits.

The repository already has a pre-commit-compatible config. It also has a
`lefthook.yml` that only fans out `pre-commit run` per hook; that is a second
hook owner and still requires `pre-commit` to be installed.

## Goals

- `prek` is the documented and installed Git hook runner.
- `.pre-commit-config.yaml` remains the source of truth; hook definitions do
  not change.
- Both `pre-commit` and `commit-msg` Git hooks are installed through prek.
- README and the config header describe the new setup.
- `lefthook.yml` and its repro script are retired.

## Non-goals

- No migration to `prek.toml`; the YAML config is compatible and still read by
  `bench/tests/test_docs_hygiene.py` and the Moon inputs.
- No changes to hook IDs, stages, args, or CI pipelines.
- No commit, push, merge, or tag unless the user requests one.

## Approaches

1. **prek only, keep the YAML config (chosen).** One runner, no pre-commit
   dependency, no duplicate hook fan-out. `prek install -t pre-commit -t
   commit-msg` owns both stages.
2. **prek + lefthook.** Keep lefthook as a parallel orchestrator and change its
   commands to `prek run`. Rejected: two hook owners, and the `commit-msg` stage
   still needs separate ownership.
3. **Migrate to `prek.toml`.** Use `prek util yaml-to-toml`. Rejected:
   unnecessary churn, breaks the existing docs test that reads the YAML, and
   loses drop-in compatibility.

## Design

- README setup block:
  - install `prek` with `uv tool install prek` (the prek docs' recommended
    PyPI path; Scoop/WinGet remain valid local alternatives);
  - install both stages with `prek install -t pre-commit -t commit-msg`;
  - run `prek run --all-files` once.
- `.pre-commit-config.yaml` header comments: replace the pre-commit setup
  commands with prek equivalents; keep the file name and hook definitions.
- Delete `lefthook.yml` and `scripts/repro_lefthook_hooks.py`. The script only
  exercises the two local checks and is named for the retired lefthook setup.
- No generated-doc regeneration is expected: `docs/llms-full.txt` is built from
  `docs/`, not README, and the docs pages only mention the config file name.

## Validation

- `prek list` shows all 17 hooks, including `commitizen`.
- `prek run --all-files --dry-run` shows the 16 pre-commit-stage hooks.
- `prek run --all-files` passes, and `git status` shows no unexpected changes.
- `moon run root:docs` passes.
- On Git 2.54+ (this machine has 2.56.1), `prek install` registers hooks in Git
  config rather than writing `.git/hooks`; verify with
  `git config --local --get-regexp '^hook\.'`.

## Risks

- The always-run MyST hook dominates `prek run --all-files`; prek makes the
  runner faster, not the build.
- First hook run downloads/prepares environments and can take a while.
- Local hook registration is machine-local and must not be committed.
