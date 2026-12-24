---
name: codemap-task-context
description: Use when starting or finishing an implementation or refactor task in a pyproject.toml project (such as bench/, guardian/, inference/, or api/) to snapshot dependencies, capture target-file impact, and record a post-edit blast-radius diff via scripts/codemap_ctx.py.
---

# Codemap Task Context

Use [scripts/codemap_ctx.py](../../../scripts/codemap_ctx.py) to isolate per-task context in a gitignored `_AGENTCTX_<uuid>/` directory without polluting the repository.

## 1. Before Editing (`prep`)

Run `prep` from the **project root containing `pyproject.toml`** (for Reflex work, pass `bench/`, **not** `bench/cerberus_bench/reflex/`, so absolute imports stay intact):

```powershell
python scripts/codemap_ctx.py prep bench --task-text "..." --task-solution "..." --file cerberus_bench/reflex/... --query ...
```

- Prints `<project_root>/_AGENTCTX_<uuid>` (save this path for `finalize`).
- Writes `_TASK.md` (timestamp, `Starting HEAD`, `Dirty Paths at Prep`, task/solution, optional `--file`/`--query` outputs), `_META.json`, and `_DEPS.json` (raw `codemap --deps --json` object).
- **Do not `read_file` raw `_DEPS.json`** (~170 KB); query it with `jq` instead:
  ```powershell
  jq '.files[] | select(.path | startswith("cerberus_bench/reflex/")) | {path, imports}' <ctx_dir>/_DEPS.json
  ```

## 2. During Work (Pass-Through Subtools)

All five subtools forward extra arguments directly to `codemap`:

- `python scripts/codemap_ctx.py find <query>` — locate symbols + importer counts (`--json` supported)
- `python scripts/codemap_ctx.py file <path>` — check `IMPORTS` and `IMPORTED BY` for a single file
- `python scripts/codemap_ctx.py deps [--json] <dir>` — live dependency graph
- `python scripts/codemap_ctx.py blast [-md] [--ref <ref>] <repo_root>` — git-diff blast radius (pass the git repository root, e.g. `.` from repo root or `..` from `bench/`, because `codemap` matches repo-relative `git diff` paths against indexed files)
- `python scripts/codemap_ctx.py handoff [-no-save] [--ref <ref>]` — agent handoff bundle (run from the git repository root for the same reason)

## 3. After Editing (`finalize`)

```powershell
python scripts/codemap_ctx.py finalize <ctx_dir>
```

- Diffs current `codemap --deps --json` (scoped to `<project_root>`) against `_DEPS.json` and runs `codemap blast-radius -md` (and optional `--handoff`) at the git repository root against `start_head` from `_META.json` (override with `--ref`).
- Writes `<ctx_dir>/_FINALIZE.md` with both comparisons explicitly labeled and pre-existing dirty paths listed.
