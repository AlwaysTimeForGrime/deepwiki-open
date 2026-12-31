---
title: "Local data and database storage under OS app-data root"
description: "Standardize Cerberus local database storage under a single OS-native user data root (%LOCALAPPDATA%\\Cerberus on Windows, XDG/Library equivalents elsewhere), separating durable MLflow history from rebuildable Reflex .rl graph caches, with explicit env/CLI overrides."
date: 2026-12-31
keywords:
  - storage
  - sqlite
  - mlflow
  - reflex
  - relate
  - localappdata
  - cerberus-ide
  - training
label: adr-0021
---

# Local data and database storage under OS app-data root

- **Status:** Proposed
- **Date:** 2026-12-31
- **Decision-makers:** Project Owner (Sol)
- **Consulted:** `cerberus-ide/`, `reflex/`, `training/`
- **Informed:** Contributors running Cerberus IDE, Reflex snapshots, or `cerberus-training` evaluations
- **Supersedes:** none
- **Related:** [ADR 0017: Guardian MLflow tracking and lineage](0017-guardian-mlflow-tracking-and-lineage.myst.md), [ADR 0019: Reflex workspace activation gate, Pyrefly config check, and status diagnostics](0019-reflex-workspace-activation-and-diagnostics.myst.md)

## Context and Problem Statement

Cerberus maintains two distinct local database workloads:

1. **MLflow tracking store (`mlflow.db` + `mlruns/`):** Durable experiment
   history, runs, metrics, traces, registered prompts, and model-lineage tags
   (currently 1,791+ traces for `guardian-eval`).
2. **Reflex Relate snapshots (`reflex-base.rl`, `reflex-layout.rl`):** Large,
   deterministic, rebuildable code-graph caches generated per workspace folder.

Prior to this decision, the two stores had drifted into conflicting ad-hoc
locations:

- `cerberus-training` delegated `tracking_uri=None` straight to MLflow's
  default, which created `mlflow.db` and `mlruns/` in whatever working directory
  the CLI was invoked from (currently `C:\Projects\Cerberus\mlflow.db` at the
  repository root).
- `cerberus-ide` (`reflexBuild.ts`) defaulted built snapshots to
  `<folder>/.cerberus/{reflex-base.rl,reflex-layout.rl}`, while older manual
  snapshots sat inside `bench/data/relate/*.rl`.
- Packaged `Cerberus.exe` stores VS Code user data under **Roaming**
  `%APPDATA%\Cerberus\User\`, whereas `cerberus-ide/src/devLauncher.ts` passes
  `--user-data-dir=%TEMP%\cerberus-ide-dev-profile`. Relying on VS Code's
  `context.storageUri` / `globalStorageUri` therefore splits dev and packaged
  storage into separate trees and exposes caches to `%TEMP%` cleanup.

We need one predictable, cross-process location contract shared by packaged
`Cerberus.exe`, `cerberus-ide:dev`, `reflex`, and `cerberus-training`.

## Decision Drivers

- **Protect durable state:** `mlflow.db` and `mlruns/` must not sit inside a
  Git working tree (vulnerable to `git clean -fdx` or folder moves) or `%TEMP%`.
- **Single path across dev and packaged hosts:** Launching Cerberus via
  `moon run cerberus-ide:dev`, packaged `Cerberus.exe`, or standalone CLI tools
  must resolve the same default store paths.
- **Correct OS storage tier:** Large binary `.rl` graphs and SQLite WAL files
  belong in **Local** app data on Windows (`%LOCALAPPDATA%`), not Roaming
  `%APPDATA%`.
- **Clear durability boundary:** Operators must be able to delete rebuildable
  Reflex caches in one command without risking MLflow history.
- **Zero repo clutter & test isolation:** Working trees stay clean; explicit
  environment variables and CLI flags override defaults cleanly for tests/CI.

## Considered Options

1. **OS-native local data root (`%LOCALAPPDATA%\Cerberus\`) with durable vs cache subtrees** (chosen)
2. **VS Code `context.storageUri` / `globalStorageUri`**
3. **Repository-local `<repo>/.cerberus/` directory**
4. **Windows Roaming `%APPDATA%\Cerberus\`**

## Decision Outcome

Chosen option: **OS-native local data root (`%LOCALAPPDATA%\Cerberus\`)**.

### Canonical Directory Layout

Resolve the root directory in this order (case-sensitive override wins):

1. `CERBERUS_DATA_DIR` environment variable (when non-empty).
2. Platform local-data directory:
   - **Windows (`win32`):** `%LOCALAPPDATA%\Cerberus` (fallback: `~\AppData\Local\Cerberus`).
   - **macOS (`darwin`):** `~/Library/Application Support/Cerberus`.
   - **Linux / other POSIX:** `$XDG_DATA_HOME/cerberus` (fallback: `~/.local/share/cerberus`).

Subdirectories under the root are partitioned by durability:

```text
<data-root>/
├── mlflow/
│   ├── mlflow.db        # durable SQLite tracking store (ADR 0017)
│   └── mlruns/          # durable artifact directory
└── reflex/
    └── <slug>-<sha12>/  # rebuildable per-folder cache
        ├── reflex-base.rl
        └── reflex-layout.rl
```

Where `<slug>` is a filesystem-safe basename of the workspace folder (e.g.
`reflex`, `bench`) and `<sha12>` is the first 12 lowercase hex characters of
the SHA-256 hash of the normalized folder path (lowercased and slash-normalized
on Windows).

### Precedence & Isolation Rules

- **MLflow (`cerberus-training`):**
  1. Explicit `--mlflow-tracking-uri` / `tracking_uri` parameter.
  2. `MLFLOW_TRACKING_URI` or `GUARDIAN_MLFLOW_TRACKING_URI` environment variable.
  3. Default: `sqlite:///<data-root>/mlflow/mlflow.db` (normalized POSIX slashes
     for SQLAlchemy URI compatibility). The `<data-root>/mlflow/` directory is
     created lazily only when creating a default client — never at import time.
  4. When launching `mlflow server`, pass matching `--backend-store-uri` and
     `--default-artifact-root <data-root>/mlflow/mlruns` so runs and artifacts
     stay co-located.
- **Reflex snapshots (`cerberus-ide`):**
  1. Explicit `baseSnapshotPath` / `targetSnapshotPath` inputs.
  2. Default: `defaultSnapshotPaths(workspaceRoot)` resolves under
     `<data-root>/reflex/<slug>-<sha12>/`.
  3. `Cerberus Status` displays the resolved `Data dir` path for quick
     inspection.
- **No silent deletion or live migration:** Code never moves or deletes an
  existing `<repo>/mlflow.db` automatically (a live `mlflow` server may hold
  SQLite locks). Operators stop the server and move `mlflow.db` + `mlruns/`
  explicitly once.

### Why Rejected Options Were Not Chosen

- **`context.storageUri` / `globalStorageUri`:** Lives under Roaming
  `%APPDATA%\Cerberus\` for packaged builds and `%TEMP%\cerberus-ide-dev-profile`
  for `devLauncher.ts`, breaking parity between dev, packaged, and CLI tools.
- **`<repo>/.cerberus/`:** Mixes durable experiment history into source repos
  (risking accidental loss on `git clean -fdx` or worktree removal) and forces
  per-repo `.gitignore` maintenance.
- **Roaming `%APPDATA%\Cerberus\`:** Unsuitable for large `.rl` graphs and
  active SQLite WAL files.

## Consequences

### Positive

- One predictable, clean location shared across `cerberus-ide:dev`, packaged
  `Cerberus.exe`, `reflex`, and `cerberus-training`.
- `git clean -fdx` can no longer wipe durable MLflow traces/lineage.
- Rebuilding or clearing Reflex caches is a single directory delete
  (`Remove-Item "$env:LOCALAPPDATA\Cerberus\reflex" -Recurse`).
- `CERBERUS_DATA_DIR` / `MLFLOW_TRACKING_URI` keep unit tests and CI isolated.

### Negative / Follow-up

- **One-time manual migration** for the existing `C:\Projects\Cerberus\mlflow.db`
  and `C:\Projects\Cerberus\mlruns\` (stop the running `mlflow` server first,
  then move both into `$env:LOCALAPPDATA\Cerberus\mlflow\`).
- Users opening old snapshots in `bench/data/relate/*.rl` can still pass them
  explicitly via *Browse for .rl snapshot…*; discovery continues to support
  explicitly browsed paths.
- Future Python-side `reflex.cli` commands can adopt the same `<data-root>/reflex/`
  resolver when invoked standalone outside `cerberus-ide`.
