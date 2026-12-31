# Pyrefly LSP memory accumulation investigation

## Summary

Investigated pyrefly language-server memory growth in the Cerberus multi-root
VS Code workspace (`cerberus.code-workspace`, folders: `bench`, `inference`,
`guardian`, `scripts`). Two distinct phenomena were found:

1. **Check churn** — repeated full-workspace rechecks triggered by
   python-envs configuration events. Root-caused and mitigated.
1. **Session memory accumulation** — each check pass allocates fresh solver
   state that is never released; RSS climbs 2 → 6–11 GB across repeated
   runs. CLI checks are bounded (≤400 MiB peak commit per project), so the
   growth is specific to the LSP session path. Matches upstream issues
   facebook/pyrefly#2452 and #2970.

Environment: Windows, VS Code multi-root workspace, meta.pyrefly extension
`1.5.9005` bundling pyrefly `1.6.0-dev.5` (dev build).

## Symptoms

- pyrefly.exe RSS grows to 6–11 GB during editing sessions and never returns
  to baseline.
- Growth correlates with *switching the active editor* between folders,
  including to files already open (no `DidOpen`/`DidChange` events fire —
  the trigger is environment resolution, not document events).
- `page_full_retain` toggling did not change peak RSS; freed segments were
  not the problem — the memory is live solver state.

## Investigation

### Phase 1: churn trigger

Extension log (`meta.pyrefly` output channel) showed repeating cycles:

- `Pyrefly binary selection` → `Client configuration applied` →
  `DidChangeConfiguration` → `Invalidated config` →
  `Cleared N dropped configs` → `Prepare to check N files` per folder.

The trigger chain: python-envs emits `onDidChangeEnvironment` on active-file
changes → pyrefly extension re-runs binary selection and pushes
`DidChangeConfiguration` → pyrefly server invalidates **all four** project
configs → full recheck of ~214 files.

Each folder's `.vscode/settings.json` contained `pythonProjects` entries
that duplicated the auto-registered folder projects, causing
oscillating/duplicate environment resolution — every focus switch looked
like an env change.

**Fix:** deleted all four `.vscode/` directories; set
`skip-lsp-config-indexing = true` in `training/pyrefly.toml` (matching the
other three projects). Result: one binary selection, one populate pass per
folder, one invalidation, then quiet. Churn eliminated.

### Phase 2: allocator analysis (mimalloc)

pyrefly.exe ships mimalloc `3.3.2` as a statically-linked Rust
`#[global_allocator]`. An injected mimalloc `3.7.2` (import-table
redirection of `malloc`/`free`/etc.) was tested with
`MIMALLOC_SHOW_STATS=1`, `MIMALLOC_VERBOSE=1`, and
`MIMALLOC_PAGE_FULL_RETAIN=0`.

Exit stats showed:

- Injected 3.7.2 served only ~7.9 MiB — internal Rust allocations bypass
  the import table entirely; the redirect captures only CRT/thin calls.
- Bundled 3.3.2 handled ~2.1 GiB peak commit for a ~4-minute session.
- `page_full_retain=0` works (3.0 GiB purged at exit) but only reclaims
  *freed* segments — it cannot shrink live working set.

Conclusion: allocator tuning cannot fix memory pyrefly never frees. The
mimalloc injection was removed from consideration; `MIMALLOC_*` env vars
already govern the bundled allocator.

### Phase 3: CLI vs LSP contrast (decisive experiment)

`pyrefly check` run per project directory (fresh process each):

| Project   | Files | Peak RSS  | Peak commit | Diagnostics |
| --------- | ----- | --------- | ----------- | ----------- |
| bench     | ~145  | 154.5 MiB | 307.2 MiB   | 14 errors   |
| inference | ~20   | 47.2 MiB  | 86.2 MiB    | 0 errors    |
| guardian  | ~46   | 171.3 MiB | 398.4 MiB   | 4 errors    |
| scripts   | ~3+   | 107.9 MiB | 261.1 MiB   | 122 errors  |

All four projects: **≤400 MiB peak commit**. Even keeping all four
projects' state simultaneously without sharing would predict ~1 GiB, far
below the observed 1.9 GiB baseline and nowhere near 6–11 GB climbs.

**Conclusion:** the memory growth is LSP-session accumulation across
repeated check passes — each `Prepare to check N files` cycle builds fresh
solver/sourcedb state without releasing the previous. The checker core is
bounded; the leak is in session state management.

## Upstream correlation

- **facebook/pyrefly#2452** — memory grows on every config change involving
  `search-path`/`site-package-path`; near-identical setup (all four
  `pyrefly.toml`s define both).
- **facebook/pyrefly#2970** — open, unresolved 100 GB blowup.
- **facebook/pyrefly#3088** — overload-resolution leak, fixed in #3089;
  proof the solver itself can leak on certain code shapes.
- **facebook/pyrefly#2302/#2174** — earlier LSP memory blowups, fixed in
  0.52.x.

The dev build `1.6.0-dev.5` does not contain a fix; both primary issues
remain open upstream.

## Secondary findings

- `training/src/cerberus_training/eval.py:426` — `anyio.run(lambda: ...)` produces
  `bad-argument-type` (`() -> CoroutineType` vs `(Unknown) -> Awaitable`);
  same TypeVarTuple/callable-inference weakness as the `start_soon` issue
  (suppressed via `# pyrefly: ignore`).
- `guardian` check reports `missing-module-attribute` for `transformers`
  and `sagemaker` — `replace-imports-with-any` covers
  `transformers.models.*` but not top-level `transformers` or `sagemaker.*`
  (remote-training-only imports).
- `scripts` check: 122 errors, dominated by `implicit-any-type-argument`
  on bare `list[dict]`/`list[list]` under `preset = "strict"`;
  `missing-import` cluster (`docutils`, `tree_sitter`, `tiktoken`,
  `adalflow`, `api.*`) because `site-package-path` borrows
  `inference/.venv` which lacks those deps.

## Mitigations in place

- Deleted per-folder `.vscode/settings.json` (stops python-envs
  `pythonProjects` churn).
- `skip-lsp-config-indexing = true` in `training/pyrefly.toml`.
- `MIMALLOC_PAGE_FULL_RETAIN=0` (machine env) — safety net for freed
  segments.
- `scripts/` env assignment set explicitly in Python Environments UI.

## Remaining options

- `Restart pyrefly client` when RSS is uncomfortable — memory is entirely
  session state.
- `--workspace-indexing-limit` in `pyrefly.lspArguments` to cap per-pass
  file counts (slows accumulation, doesn't stop it).
- Fewer workspace folders — largest structural reduction in held state.
- Upstream report with the CLI-vs-LSP contrast as the headline evidence.

## Reproduction recipe (for upstream report)

1. Multi-root VS Code workspace, ≥2 folders each with `pyrefly.toml`
   defining `search-path` and `site-package-path`.
1. `preset = "strict"`, ~200 files total.
1. Trigger `DidChangeConfiguration` repeatedly (edit a file, or change
   python environment selection).
1. Observe log cycle: `Invalidated config` → `Cleared N dropped configs`
   → `Prepare to check N files` → RSS climbs and never returns.
1. Control: `pyrefly check` per folder in fresh processes peaks ≤400 MiB.

Title: LSP memory grows on every DidChangeConfiguration: unconditional modified flag + pointer-identity config comparison force full state rebuilds

Body:

Summary
Every workspace/didChangeConfiguration notification — including ones where no effective setting changed — triggers a full invalidate_config → dirty-find on every module → Require::Everything recheck → complete LoaderFindCache rebuild → commit that briefly holds two full generations of module state. On large multi-root workspaces this produces multi-GB transient peaks that ratchet RSS upward (mimalloc retains freed pages), and repeated cycles show steady memory growth.

Trigger
Workspaces::apply_client_configuration sets modified = true unconditionally whenever pythonPath is present in the python configuration section (pyrefly/lib/lsp/non_wasm/workspace.rs:595-599). The VS Code extension's overridePythonPath middleware injects pythonPath into every workspace/configuration response, so every DidChangeConfiguration — including spurious ones emitted by python-envs' onDidChangeInterpreter when the interpreter didn't actually change — marks the config modified. The same unconditional pattern exists for search_path (:610), project_excludes (:614), and lsp_analysis_config (:678, :690); sibling settings correctly use set_if_changed (:478, :658-673).

Amplifier
Transaction::invalidate_config (pyrefly/lib/state/state.rs:3315) clears the ConfigFinder and re-resolves each module's ConfigFile. The change check compares `ArcId<ConfigFile>` with !=, which is pointer identity (crates/pyrefly_util/src/arc_id.rs:47-53). Since a finder reload always produces a fresh ArcId, config2 != old is true for every module even when the reloaded config is value-identical → set_dirty_find on all modules → full recheck. Loaders are keyed by (`ArcId<ConfigFile>`, `Option<SitePackagePath>`) (state.rs:1042), so each cycle also allocates fresh empty LoaderFindCaches (state.rs:2726-2744) that re-accumulate all find_import results; for origin-dependent configs this is O(modules × origins) entries (loader.rs:252-269).

Residual retention
Server::indexed_configs: `HashSet<ArcId<ConfigFile>>` (server.rs:1265; inserts at :3926/:3937/:3960) holds strong refs to every distinct config pointer ever indexed — never cleaned.
StateData::modules is insert-only; modules that fall out of config scope after real config changes are never evicted (this is the remaining half of #2452's mechanism — the loader GC landed in f811110, module eviction did not).
Proposed fixes
set_if_changed for client_interpreter (and audit the other unconditional modified sites).
Dedup ConfigFile by value in WorkspaceConfigConfigurer::configure — ConfigFile already derives PartialEq (config.rs:747); reusing the ArcId of a value-equal config makes invalidate_config a no-op for unchanged settings.
indexed_configs → WeakArcId or key by config source path.
Extension-side: skip DidChangeConfiguration when onDidChangeInterpreter reports unchanged old/new executables.
Repro
Multi-root workspace, several pyrefly.toml projects, VS Code + Pyrefly extension. Watch the pyrefly output channel: each "Invalidated config, prepare to recheck open files" is preceded by a DidChangeConfiguration with empty/unchanged settings; process RSS steps up after each cycle and does not return to baseline.

Patch A — set_if_changed for pythonPath (the trigger fix)
pyrefly/lib/lsp/non_wasm/workspace.rs, ~line 595:

// before
if let Some(python_path) = config.python_path {
self.update_workspace(scope_uri, |workspace, \_| {
\*modified = true;
workspace.client_interpreter = Some(PathBuf::from(python_path));
});
}

// after
if let Some(python_path) = config.python_path {
self.update_workspace(scope_uri, |workspace, \_| {
set_if_changed(
&mut workspace.client_interpreter,
Some(PathBuf::from(python_path)),
modified,
);
});
}
client_interpreter is `Option<PathBuf>` and `PathBuf: PartialEq`, so set_if_changed applies directly. With this, the extension's spurious DidChangeConfiguration injects the same interpreter path → modified stays false → no invalidate_config → no recheck. Same one-line pattern works for search_path (:610) and lsp_analysis_config (:678/:690) if those types are PartialEq — worth doing for consistency, but pythonPath is the one your extension always sends.

Patch B — config dedup by value (the amplifier fix)
This makes invalidate_config a no-op whenever the reloaded config is value-identical, protecting all callers (settings changes, watched config files, CLI incremental).

workspace.rs, in WorkspaceConfigConfigurer::configure, replace line ~190:

// before
let config = ArcId::new(config);

// after
let config = self
.0
.loaded_configs
.get_value_equal(&config)
.unwrap_or_else(|| ArcId::new(config));
And add to WeakConfigCache (workspace.rs:213):

/// Returns a live config equal to `config` by value, if one exists.
/// `ConfigFile`'s `PartialEq` ignores derived fields (`source_db`,
/// `target_configs`, `resolved_configs`), so equality means the resolved
/// configuration is identical and the existing `ArcId` can be reused —
/// keeping `ArcId` pointer-identity comparisons in `invalidate_config` stable.
pub(crate) fn get_value_equal(&self, config: &ConfigFile) -> `Option<ArcId<ConfigFile>>` {
self.clean_and_get_configs()
.into_iter()
.find(|c| c.as_ref() == config)
}
Caveat to note in the PR: deduped configs share the ArcId\<RwLock\<…>> interior fields (target_configs, resolved_configs) — consistent because the configs are value-equal anyway, but reviewers will ask.

Patch C — indexed_configs strong-ref leak
server.rs: change field type to `Mutex<HashSet<WeakArcId<ConfigFile>>>`, add use pyrefly_util::arc_id::WeakArcId;, and replace the three self.indexed_configs.lock().insert(config.dupe()) sites (:3926, :3937, :3960) with a helper:

fn mark_config_indexed(&self, config: `&ArcId<ConfigFile>`) -> bool {
let mut indexed_configs = self.indexed_configs.lock();
indexed_configs.retain(|indexed| !indexed.vacant());
indexed_configs.insert(config.downgrade())
}
Extension side — deferred
The python-environments API's onDidChangeEnvironment payload shape isn't in your tree (no node_modules types), and I'd be guessing at the event fields. Patch A makes it unnecessary for your case; if you want it anyway, run npm install in lsp/ first and I can read the actual .d.ts.

Verify
cargo build in C:\\Projects\\pyrefly — then run the LSP binary against your workspace and watch for "Invalidated config" lines: after Patch A they should only appear on real setting changes. If you want belt-and-suspenders measurement, the state.modules.len()/indexed_configs.len() logging idea from earlier slots into commit_transaction_inner (~state.rs:5247, right before P::publish).

Patch A is ~6 lines and low-risk — start there, confirm the recheck storm stops, then decide if B/C are worth upstreaming.

## Resolution: local patches verified (2026-12-20)

All three patches were applied to a local checkout of pyrefly
(`C:\Projects\pyrefly`, upstream `main` as of ~1 hr before patching,
`1.6.0-dev.5`) and built in release mode. The resulting
`target/release/pyrefly.exe` was swapped into the extension's
`bin/pyrefly.exe` (original preserved as `pyrefly.exe.bak`).

### Patches applied

- **Patch A (trigger):** `pyrefly/lib/lsp/non_wasm/workspace.rs` —
  `set_if_changed` for `client_interpreter` (pythonPath), `search_path`,
  and both `lsp_analysis_config` sites, replacing unconditional
  `*modified = true`. Added `PartialEq, Eq` derives to
  `LspAnalysisConfig` (workspace.rs) and `InlayHintConfig`
  (`lib/state/lsp.rs`); removed a now-unfulfilled `#[expect(dead_code)]`
  on `InlayHintConfig::pytest_parameters`.
- **Patch B (amplifier):** `WeakConfigCache::get_value_equal` added;
  `WorkspaceConfigConfigurer::configure` reuses the `ArcId` of a
  value-equal live `ConfigFile` instead of always allocating a fresh one.
  `ConfigFile`'s derivative `PartialEq` already ignores derived fields
  (`source_db`, `fallback_source_db`, `module_names`, `target_configs`,
  `resolved_configs`, `synthesized_preset_reason`,
  `extended_config_paths`), so equality means the resolved configuration
  is identical. `skip_lsp_config_indexing` is *not* ignored, so real
  config changes still invalidate correctly. A regression test,
  `config::tests::partial_eq_covers_semantic_fields` in
  `crates/pyrefly_config/src/config.rs`, serializes an exhaustive
  `ConfigFile`/`ConfigBase` struct literal (no `..Default::default()`,
  so adding a field is a compile error until it is classified), mutates
  every serialized leaf — scalar replacement and removal — resolves each
  variant via `configure_at`, and asserts the configs compare unequal.
  This codifies the invariant that every analysis-relevant field
  participates in `PartialEq`, including nested `errors`, `sub-config`,
  `coverage`, interpreter, and build-system settings.
- **Patch C (retention):** `Server::indexed_configs` changed from
  `HashSet<ArcId<ConfigFile>>` to `HashSet<WeakArcId<ConfigFile>>` with a
  `mark_config_indexed` helper that purges vacant weak refs before
  inserting `config.downgrade()`.

### Verification

- `cargo check -p pyrefly` clean; `cargo fmt --check` clean;
  `test.py --no-test --no-tensor-shapes --no-conformance --no-jsonschema
  --no-extension` clean; all 24 `lsp::non_wasm::workspace` unit tests
  pass (including the `apply_client_configuration_modified_bit` suite).
- Debug build crashed in LSP on an unrelated pre-existing
  `debug_assert!` (`binding/bindings.rs:4465`, "bodies are recorded in
  source order") — debug-only assertion, compiled out in release; worth a
  separate upstream report since release CI never sees it.
- **Release build, same workspace/settings:** fresh server start with
  `guardian` indexing enabled (`skip-lsp-config-indexing` flipped to
  `false`, 24 project files + ~414 site-packages entries) peaked at
  **~800 MB** (594 MiB WS / 825 MiB private). Previous binary on the
  same restart procedure: ~5 GB minimum, 6–7 GB with indexing.
- Flipping `training/pyrefly.toml` live triggered config invalidation
  with no memory spike (previously an explosion trigger).

### Interpretation

The dominant cost was never the indexed working set itself — it was the
repeated `invalidate_config` → dirty-find-all → `LoaderFindCache` rebuild
→ 2× commit peak cycle, driven by spurious `DidChangeConfiguration`
events from python-envs. Patch A removes the spurious triggers; Patch B
makes even genuine reloads cheap when the resolved config is unchanged;
Patch C stops config-pointer accumulation. Unpatched residuals
(insert-only `state.modules`, per-origin loader caches on *real* config
changes) did not manifest in this workload.

### Upstream split (suggested)

1. `set_if_changed` for remaining unconditional `modified` sites —
   smallest, clearly correct.
2. Config value-dedup in `WorkspaceConfigConfigurer::configure` —
   fixes the amplifier for all callers (LSP settings, watched config
   files, CLI incremental).
3. `indexed_configs` → `WeakArcId` — hygiene.
4. Separate issue: `record_body_scope` debug assertion fires under
   `-j 4` on real-world code (release builds unaffected).
