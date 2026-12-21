# Pyrefly LSP memory growth — root-cause report

Detailed technical writeup of the pyrefly language-server memory growth
investigated in the Cerberus multi-root VS Code workspace. Companion to
[pyrefly-mem-leak.myst.md](pyrefly-mem-leak.myst.md), which covers the
investigation timeline; this document focuses on the mechanism, with file
and line references into the pyrefly checkout at `C:\Projects\pyrefly`
(upstream `main`, version `1.6.0-dev.5`, patched locally).

## Result

Three patches applied to the local pyrefly checkout reduced the language
server from **6–11 GB RSS (unusable; 2–3 GB free system-wide)** to
**~800 MB** on the same workspace with LSP config indexing enabled for the
real workload (`guardian`: 24 project files, ~414 site-packages entries).
All checks, formatting, lint, and the `lsp::non_wasm::workspace` unit tests
pass.

## Architecture context

Pyrefly's LSP server keeps incremental analysis state in `State`
(`pyrefly/lib/state/state.rs`). Work proceeds in `Transaction`s; a
committable transaction is the only kind allowed to publish. The relevant
structures:

- `StateData` (`state.rs:1037`–`1057`) holds `stdlib`, `modules`,
  `loaders`, `dir_cache`, `memory`, `now`, `generation`, and
  `import_cycles`.
- `loaders` is keyed by `(ArcId<ConfigFile>, Option<SitePackagePath>)`
  (`state.rs:1042`) and maps to `Arc<LoaderFindCache>` — the per-config
  import-resolution cache.
- `ModuleData`/`ModuleDataMut` (`state.rs:907`–`964`) hold per-module
  bindings with copy-on-write `imports`/`deps`/`rdeps`.
- `Transaction::invalidate_config` (`state.rs:3315`) is the heavy
  invalidation: it clears the `ConfigFinder` (`state.rs:3322`),
  re-resolves every module's `ConfigFile`, and marks modules dirty when
  the config "changed".
- `commit_transaction` (`state.rs:5090`) → `commit_transaction_inner`
  (`state.rs:5118`) freezes `ModuleDataMut` into `ModuleData`, takes the
  state write lock, bumps `generation` when inputs changed, applies the
  memory overlay, GCs stale loaders keyed by dead `ArcId<ConfigFile>`s,
  and publishes — briefly holding two generations of module state.
- `TransactionManager` (`pyrefly/lib/state/transaction_manager.rs`)
  hands out committable transactions when the commit lock is free, or
  saved read-only transactions otherwise, so IDE requests never stall
  behind a recheck.

Identity is the crux: `ArcId<T>` (`crates/pyrefly_util/src/arc_id.rs`)
implements `PartialEq`/`Hash` by **pointer identity** (`arc_id.rs:47-53`,
`87-91`), not by value. `WeakArcId<T>` (`arc_id.rs:126`) hashes/compares
by the same pointer id without keeping the allocation alive, and
`vacant()` (`arc_id.rs:140`) reports whether the referent is gone.

## The trigger chain

### 1. Client side (VS Code extension)

`lsp/src/extension.ts` in the pyrefly repo:

- `overridePythonPath` (`extension.ts:216`–`235`) is a
  `workspace/configuration` middleware that injects `pythonPath` into
  every `python`-section configuration response, using the Python
  environment API's `getInterpreterPath`. Comment at `extension.ts:204`–`214`
  explains this exists because VS Code no longer stores `pythonPath` in
  configuration.
- `pythonEnv.onDidChangeInterpreter` (`extension.ts:388`–`407`) fires when
  the Python Environments extension reports an interpreter change. If the
  server isn't restarted, it sends `workspace/didChangeConfiguration` with
  **empty settings** (`extension.ts:398`–`400`) — the payload carries no
  information; the server must re-request configuration to learn anything.
- A second `onDidChangeConfiguration` handler (`extension.ts:410`–`414`)
  forwards notifications when `python.pyrefly` settings change.

In the Cerberus workspace, python-envs emitted interpreter-change events
on editor focus switches (environment re-resolution), producing a
`DidChangeConfiguration` storm even though nothing effective changed.

### 2. Server side: settings → `modified` flag

`Server::did_change_configuration` (`server.rs:5074`) requests fresh
configuration from the client and funnels responses through
`apply_client_settings`-style paths (`server.rs:3338`, `3350`); when
`modified` comes back true it calls
`invalidate_config_and_validate_in_memory` (`server.rs:7205`, invoked at
`server.rs:5095`/`5128`), which queues a recheck whose closure calls
`Transaction::invalidate_config`.

`Workspaces::apply_client_configuration`
(`pyrefly/lib/lsp/non_wasm/workspace.rs:598`) parses the `python`
configuration section and updates per-workspace state. Before the patch,
three groups of settings set `*modified = true` **unconditionally** when
present, bypassing the `set_if_changed` helper (`workspace.rs:498`):

- `client_interpreter` from `pythonPath` (~old line 595)
- `search_path` from `python.extraPaths` (~old line 608)
- `lsp_analysis_config` from the analysis settings (~old lines 677/690)

`project_excludes` already used `set_if_changed` (`workspace.rs:753`).

Because `overridePythonPath` injects `pythonPath` into **every**
configuration response, every `DidChangeConfiguration` — including the
spurious empty-settings ones from `onDidChangeInterpreter` — set
`modified = true` and forced a full `invalidate_config`.

### 3. The amplifier: pointer-identity config comparison

`Transaction::invalidate_config` (`state.rs:3315`–`3370`):

1. `config_finder.clear()` (`state.rs:3322`) — drops all cached
   `ConfigFile` resolutions.
2. For each module handle, `get_config(handle)` re-resolves the config,
   producing a **fresh `ArcId<ConfigFile>`** every time.
3. The change check `config2 != *module_data.config.read()`
   (`state.rs:3329`, `3351`) uses `ArcId`'s pointer-identity `PartialEq`
   — so a value-identical reload still compares **unequal**.
4. Every module gets `set_dirty_find` (`state.rs:3344`, `3365`) → full
   recheck of all open/indexed files.

Worse, `loaders` is keyed by `ArcId<ConfigFile>` (`state.rs:1042`), so
each invalidation also allocates brand-new empty `LoaderFindCache`s via
`get_cached_loader` (`state.rs:2726`), which then re-accumulate every
`find_import` result. For configs with origin-dependent resolution this
is O(modules × origins) entries per cycle (`loader.rs`).

Net effect per spurious `DidChangeConfiguration`: dirty-find on every
module → `Require::Everything` recheck → complete loader-cache rebuild →
commit holding two generations of module state (`commit_transaction_inner`,
`state.rs:5118`). mimalloc retains the freed peak, so RSS ratchets upward
and never returns to baseline.

### 4. Residual retention

- `Server::indexed_configs` was `Mutex<HashSet<ArcId<ConfigFile>>>`
  (now `server.rs:1268` as `HashSet<WeakArcId<ConfigFile>>`), inserted at
  the three indexing sites — strong refs kept every config pointer ever
  indexed alive forever.
- `StateData::modules` is insert-only; modules that fall out of config
  scope after *real* config changes are never evicted (the unaddressed
  half of upstream #2452 — the loader GC landed in `f811110`, module
  eviction did not).

## The patches

### Patch A — `set_if_changed` for unconditional `modified` sites

`workspace.rs`: replaced `*modified = true` with `set_if_changed`
(`workspace.rs:498`) for `client_interpreter` (~:617), `search_path`
(:633), and both `lsp_analysis_config` sites (:700, :710). Required
deriving `PartialEq, Eq` on `LspAnalysisConfig` (`workspace.rs`) and
`InlayHintConfig` (`lib/state/lsp.rs`); the derive made the
`#[expect(dead_code)]` on `InlayHintConfig::pytest_parameters` unfulfilled
and it was removed.

Effect: a `DidChangeConfiguration` carrying an unchanged `pythonPath`
leaves `modified = false` → no `invalidate_config` → no recheck.

### Patch B — config value-dedup

`ConfigFile` (`crates/pyrefly_config/src/config.rs:748`) already derives
`PartialEq`/`Eq` via `derivative`, which **ignores** derived fields:
`source_db` (:925), `fallback_source_db` (:932), `module_names` (:938),
`target_configs` (:947), `resolved_configs` (:952),
`synthesized_preset_reason` (:994), `extended_config_paths` (:1001).
Every user-visible setting — including `skip_lsp_config_indexing` (:968)
— participates in equality.

Added `WeakConfigCache::get_value_equal` (`workspace.rs:247`), which
scans `clean_and_get_configs()` (:231) for a live config equal by value
and returns its existing `ArcId`. `WorkspaceConfigConfigurer::configure`
(`workspace.rs:~89`, dedup call at :196) now reuses that `ArcId` instead
of `ArcId::new(config)`.

Effect: `invalidate_config`'s pointer-identity comparison now sees the
**same** `ArcId` for a value-identical reload → `config2 == old` → no
`set_dirty_find` → the whole invalidation becomes a no-op. This protects
all callers: LSP settings, watched config files, CLI incremental.

Caveat for upstream review: deduped configs share interior
`ArcId<RwLock<…>>` fields (`target_configs`, `resolved_configs`) —
consistent because the configs are value-equal, but worth noting.

### Patch C — `indexed_configs` → weak refs

`server.rs`: field type changed to
`Mutex<HashSet<WeakArcId<ConfigFile>>>` (:1268), import added (:253),
and a `mark_config_indexed` helper (:3920) purges vacant weak refs
(`retain(|i| !i.vacant())`) before inserting `config.downgrade()`. The
three call sites — `populate_project_files_if_necessary`
(`IndexingMode::LazyNonBlockingBackground` :3938,
`LazyBlocking` :3949) and `populate_project_files_for_configs` (:3972) —
now go through it.

Effect: `indexed_configs` no longer pins every historical config
allocation; entries die with their configs.

## Verification

- `cargo check -p pyrefly` — clean.
- `cargo fmt -- --check` — clean.
- `test.py --no-test --no-tensor-shapes --no-conformance --no-jsonschema
  --no-extension` — clean (two pre-existing clippy warnings in
  `pyrefly_graph`/`pyrefly_build`, unrelated).
- `cargo test -p pyrefly --lib lsp::non_wasm::workspace` — 24/24 pass,
  including the `apply_client_configuration_modified_bit` suite covering
  the modified-flag semantics.
- **Debug build caveat:** the debug binary panicked in the LSP on a
  pre-existing `debug_assert!` at `binding/bindings.rs:4465`
  ("bodies are recorded in source order", inside `record_body_scope`,
  :4456) while indexing the workspace under `-j 4`. Debug-only
  assertion, compiled out in release; unrelated to the patches but a
  genuine upstream bug worth reporting separately — release CI never
  exercises it.
- **Release build, live test:** swapped `target/release/pyrefly.exe`
  into the extension's `bin/pyrefly.exe`. Fresh server start with
  guardian indexing enabled (`skip-lsp-config-indexing` flipped to
  `false` in `guardian/pyrefly.toml`): peak **~800 MB** (594 MiB WS /
  825 MiB private) versus **~5 GB minimum / 6–7 GB with indexing** on
  the bundled binary under identical settings. A live `pyrefly.toml`
  edit triggered config invalidation with no memory spike.

## Why this was a general bug, not a config quirk

The unconditional `modified` flag and pointer-identity config comparison
are upstream code paths exercised by *any* VS Code client that sends
`pythonPath` — which the extension's own `overridePythonPath` middleware
guarantees for every `python`-section configuration request. What the
Cerberus setup contributed was **frequency** (python-envs interpreter
events on focus change) and **cost per cycle** (4 roots ×
`search-path`/`site-package-path` configs × large site-packages trees).
Upstream issues #2452 (closed, partially fixed by `f811110`) and #2970
(open, 100 GB report) indicate others hit variants of the same mechanism.

## Upstream split (suggested)

1. `set_if_changed` for the remaining unconditional `modified` sites —
   smallest, clearly correct.
2. Config value-dedup in `WorkspaceConfigConfigurer::configure` —
   fixes the amplifier for all callers.
3. `indexed_configs` → `WeakArcId` — retention hygiene.
4. Separate issue: `record_body_scope` debug assertion fires under
   parallel binding on real-world code.
