---
title: "Moon-wrapped Gulp subtasks for incremental VSCodium client builds"
description: "Evaluate wrapping upstream VSCodium/VS Code Gulp subtasks under Moon tasks with checks.fingerprint caching for fast inner-loop UI/patch builds without adopting Gulp across first-party Cerberus packages."
date: 2026-12-29
keywords:
  - codium-shell
  - moon
  - gulp
  - vscodium
  - esbuild
  - incremental-build
label: adr-0015
---

# Moon-wrapped Gulp subtasks for incremental VSCodium client builds

- **Status:** TBD
- **Decision owner:** Desktop Shell (`codium-shell/`) & IDE Tooling (`ide-extensions/`)
- **Consulted:** Project Owner (Sol)
- **Supersedes:** none
- **Related:** [codium-shell Moon config](../../codium-shell/moon.yml), [ide-extensions Moon config](../../ide-extensions/moon.yml), [Moonrepo Integration](../tooling/moon-integration.myst.md), [ADR 0010](0010-moonrepo-test-runner-modernization.myst.md)

## Context and Problem Statement

Cerberus ships a custom desktop build derived from VSCodium in `.vscodium/`, built and branded by `codium-shell/`. Today, `codium-shell:build` runs the monolithic VSCodium shell pipeline (`./dev/build.sh -s` → `build.sh` → `prepare_vscode.sh` → `npm run gulp vscode-min-prepack` → `npm run gulp vscode-win32-x64-min-packing` → `build_cli.sh` → `syncExtensionPayload`).

Modifying even a small VS Code workbench overlay (such as [01-builtin-extensions-view.patch](../../codium-shell/overlays/patches/user/01-builtin-extensions-view.patch) in `.vscodium/vscode/src/vs/workbench/contrib/extensions/browser/extensionsViewlet.ts`) forces a full end-to-end rebuild:

1. `dev/build.sh -s` deletes `VSCode-win32-x64/` (`rm -rf vscode-* VSCode-*`), discarding all previously unpacked extensions from `ide-extensions:sync`.
2. `prepare_vscode.sh` requires a clean `.vscodium/vscode` git checkout (`--reset-vscode`) so upstream VSCodium patches (such as `00-ui-custom-font.patch`) and Cerberus `patches/user/*.patch` files apply without conflict.
3. `build.sh` recompiles all built-in extensions (`vscode-min-prepack`), re-runs full Electron/Win32 packaging (`vscode-win32-x64-min-packing`), and recompiles the Rust OpenSSL/tunnel CLI wrapper (`build_cli.sh`), turning a ~98s JavaScript bundle step (`esbuild-bundle-win32-x64-min`) into a ~10+ minute full build.

At the same time, upstream `.vscodium/vscode/gulpfile.mjs` and `build/gulpfile.vscode.ts` already decompose the VS Code build into targeted Gulp subtasks (`tsgo-typecheck`, `esbuild-out-build`, `esbuild-vscode-min`, `esbuild-bundle-win32-x64-min`, `vscode-min-prepack`, `vscode-win32-x64-min-packing`, `vscode-win32-x64-min-ci`). Meanwhile, [ide-extensions/scripts/extensions_cli.py](../../ide-extensions/scripts/extensions_cli.py) demonstrates that Moon `checks.fingerprint` can safely track gitignored source trees (`/.extensions/`) and trigger rebuilds only when source or overlay inputs change.

Should Cerberus wrap targeted upstream `.vscodium/vscode` (and optionally `vscode-python`) Gulp subtasks under Moon tasks with custom `checks.fingerprint` change detection, while keeping Gulp isolated to upstream forks rather than adopting it in first-party Cerberus packages?

## Decision Drivers

- **Inner-loop iteration speed:** Compiling a workbench TypeScript edit or overlay patch must not require wiping `VSCode-win32-x64/` or recompiling Rust (`build_cli.sh`) and unchanged built-in extensions.
- **Zero-configuration invocation & accurate caching:** Developers should invoke `moon run codium-shell:...` with automated compact `PATH`, `.nvmrc` Node resolution, `NODE_OPTIONS=--max-old-space-size=8192`, and `ForceImportBeforeCppProps` env setup rather than hand-invoking `gulp` inside `.vscodium/vscode/`. Because `/.vscodium/` is gitignored, naive Moon `inputs:` globs ignore it; custom `checks.fingerprint` scripts are required for cache correctness.
- **No build-system sprawl in Cerberus-owned code:** First-party packages (`reflex/`, `bench/`, `cerberus-ide/`, `reflex-web/`) already use `moon`, `uv`, `esbuild`, and `vite`. Adding `gulp` + `vinyl` plugins to first-party projects adds duplication without benefit.
- **Artifact integrity:** Incremental builds must preserve `cerberus-ide` (`syncExtensionPayload`), `.extensions/private/*.vsix` unpacked payloads, NLS localization strings (`nls.metadata.json` / `nls.messages.json`), and Electron native/cache invariants (or explicitly know when a full `codium-shell:build` is required).

## Considered Options

- **Option 1: Wrap Targeted Upstream Gulp Subtasks Under `codium-shell` Moon Tasks With `checks.fingerprint` (Proposed / TBD)**
- **Option 2: Status Quo — Run Full `dev/build.sh -s` Rebuilds (`codium-shell:build`) for Every Change**
- **Option 3: Adopt Gulp Repository-Wide as Cerberus's Primary Task Runner Across First-Party Packages**
- **Option 4: Reimplement VS Code's Client Bundling Outside `gulpfile.mjs` in Custom `codium-shell` Scripts**

## Decision Outcome

**Status: TBD.** Option 1 (wrapping targeted upstream Gulp subtasks inside Moon tasks with `checks.fingerprint`, while keeping Gulp out of first-party Cerberus packages) is the leading candidate direction, pending resolution of the open questions below before moving this record to `Accepted`.

## Proposed Design Invariants

If Option 1 is adopted:

1. **Boundary between Moon and Gulp:** Moon remains the sole user-facing task runner and cross-project dependency/cache layer (`moon run codium-shell:*`). Gulp is only invoked as an implementation detail inside upstream directories that already ship a `gulpfile` (`.vscodium/vscode/` and `.extensions/src/vscode-python/`). No `gulp` dependency is added to `cerberus-ide/`, `reflex-web/`, or root `package.json`.
2. **Authoritative full build stays intact:** `codium-shell:build` (`./dev/build.sh -s`) remains the clean full-distribution task (Rust CLI, Inno updater, full built-in extension pack, policies, full clean `VSCode-win32-x64/`). Incremental Gulp-backed tasks are explicitly scoped dev-acceleration targets (e.g., `typecheck`, `compile-client`, `pack-app`).
3. **Gitignore-aware fingerprinting (`checks.fingerprint`):** Because `/.vscodium/` is gitignored, incremental Moon tasks must declare `checks: [{ check: "fingerprint", script: "...", hash: "stdout" }]` hashing `codium-shell/overlays/**`, `.vscodium/vscode` `HEAD` + dirty/untracked source files (excluding `.build/`, `out*/`, `node_modules/`), Node version, and output presence—mirroring [ide-extensions/scripts/extensions_cli.py](../../ide-extensions/scripts/extensions_cli.py) without hashing mutable output bytes directly inside the input fingerprint.
4. **Preserve bundled extensions & overlays:** Incremental client tasks must never wipe `VSCode-win32-x64/resources/app/extensions/` silently without triggering `codium-shell:sync` and `ide-extensions:sync` afterwards.

### Open Questions to Resolve Before Acceptance (TBD)

1. **Minimum viable Gulp target for safe desktop launch:** Does running `gulp esbuild-vscode-min` (writing `out-vscode-min/`) plus syncing `out-vscode-min/` into `VSCode-win32-x64/resources/app/out/` produce valid NLS strings and V8 bytecode cache (`generateNodeCompileCacheTask`), or is `gulp vscode-win32-x64-min-packing` (which bundles `writeISODate`, `esbuildBundleTask`, `packageTask`, `patchWin32DependenciesTask`, and `generateNodeCompileCacheTask`, taking ~2–3 minutes instead of rebuilding Rust `build_cli.sh`) the safest incremental boundary?
2. **Patch workflow conflict avoidance:** When iterating on `codium-shell/overlays/patches/user/*.patch` without wiping `VSCode-win32-x64/`, should a dev helper cleanly revert/re-apply `overlays/patches/user/*.patch` inside `.vscodium/vscode` in-place rather than running `--reset-vscode` + all upstream `prepare_vscode.sh` patches?
3. **Electron code cache invalidation:** `gulpfile.vscode.ts` generates Node/V8 compile cache during `vscode-win32-x64-min-ci`; tests must confirm whether updating `resources/app/out/` alone leaves stale compile-cache entries or works seamlessly.
4. **Typecheck gating:** Should `codium-shell:compile-client` depend on `codium-shell:typecheck` (`gulp tsgo-typecheck`, powered by Go TypeScript 7) by default, or keep `typecheck` separate to stay under ~100s?

### Consequences

- **Good (if adopted):**
  - Cuts UI/workbench patch rebuild latency significantly by skipping Rust CLI (`cargo build` for `cerberus-tunnel`/OpenSSL), built-in extension recompilation, and source resets when untouched.
  - Gives `codium-shell` the same `<1s` Moon cache-hit behavior already achieved in `ide-extensions` when no `.vscodium/vscode/src` or `codium-shell/overlays` changes occurred.
  - Preserves Moon as a single consistent interface across the whole monorepo (`docs/`, `bench/`, `reflex/`, `cerberus-ide/`, `reflex-web/`, `codium-shell/`, `ide-extensions/`).
- **Bad / Risks:**
  - Introduces coupling to upstream VS Code Gulp task names (`esbuild-vscode-min`, `tsgo-typecheck`, `vscode-win32-x64-min-packing`), which can shift across VSCodium `upstream.json` bumps.
  - Partial syncs into `VSCode-win32-x64/resources/app/out/` risk skewing NLS metadata (`nls.metadata.json`), product stamping, or V8 compile caches unless verified by a confirmation check.

### Proposed Confirmation Plan (Before Switching From `TBD` to `Accepted`)

1. Prototype `codium-shell:typecheck` (`gulp tsgo-typecheck`) and `codium-shell:compile-client` behind `checks.fingerprint` on a clean `.vscodium/vscode` tree.
2. Modify a string inside `extensionsViewlet.ts` (`01-builtin-extensions-view.patch`), verify `codium-shell:compile-client` invalidates, compiles in isolation, preserves `ide-extensions:sync` extensions + `Built-in` UI text at runtime, and hits Moon cache on an immediate second invocation.
3. Verify `.vscodium/upstream.json` compatibility checks cleanly detect if Microsoft renames target Gulp tasks.

## Proposed Solution Outline

```text
codium-shell/moon.yml
  ├── typecheck        ──▶ fingerprint(vscode/src + overlays/patches)
  │                         └─▶ gulp tsgo-typecheck
  ├── compile-client   ──▶ fingerprint(vscode/src + overlays + resources/app/out)
  │                         └─▶ apply user patches / gulp esbuild-vscode-min (or min-packing)
  │                         └─▶ re-sync cerberus-ide + verify ide-extensions:sync
  └── build (existing) ──▶ full ./dev/build.sh -s (Rust CLI + clean distribution)
```

- **Orchestrator:** Moon owns environment injection (`.nvmrc` Node, `MAX_OLD_SPACE_SIZE`, compact `PATH`), task graph ordering (`sync` after `compile-client`), and cache keys via `checks.fingerprint`.
- **Execution:** A thin Node/Python runner inside `codium-shell/scripts/` invokes `.vscodium/vscode`'s existing `./node_modules/gulp/bin/gulp.js` with `node --experimental-strip-types`.

## Pros and Cons of the Options

### Option 1: Wrap Targeted Upstream Gulp Subtasks Under `codium-shell` Moon Tasks (Proposed / TBD)

- **Good**, because it leverages Microsoft's maintained bundling, NLS, and `tsgo` logic inside `.vscodium/vscode/build/gulpfile.vscode.ts` without rewriting it.
- **Good**, because Moon + `checks.fingerprint` skips Gulp completely when nothing in `.vscodium/vscode/src` or `codium-shell/overlays` changed.
- **Good**, because first-party Cerberus projects stay free of Gulp.
- **Bad**, because internal Gulp task names (`vscode-win32-x64-min-packing`, `esbuild-vscode-min`) are upstream implementation details that must be re-verified on VS Code major upgrades.

### Option 2: Status Quo — Full `dev/build.sh -s` Only (`codium-shell:build`)

- **Good**, because zero extra wrapper scripts or partial-artifact invariants need maintenance; every build starts from clean state.
- **Bad**, because every small UI overlay tweak takes ~10+ minutes, recompiles Rust CLI binaries, and deletes unpacked `.extensions/` bundles.

### Option 3: Adopt Gulp Repository-Wide Across Cerberus Packages

- **Good**, because developers would use one JS task syntax if everything were Node.js.
- **Bad**, because Cerberus is predominantly Python (`reflex`, `bench`, `guardian`, `inference`, `api`) + Rust/Cargo (`pet`) + Vite/esbuild, where Gulp adds legacy Node plugin boilerplate and lacks Moon's cross-language DAG and cache-hit restores.

### Option 4: Reimplement VS Code Client Bundling Without `gulpfile.mjs`

- **Good**, because builds wouldn't invoke Gulp at all.
- **Bad**, because VS Code's bundle pipeline (`build/lib/esbuild.ts`, NLS extraction, CSS/worker entrypoints, win32 dependency patching, and `tsgo` flags) is tightly coupled across hundreds of lines of build helpers; duplicating it would drift on every `upstream.json` update.

## More Information

- [codium-shell/moon.yml](../../codium-shell/moon.yml) — Current `rebrand`, `doctor`, `bootstrap`, `sync`, and `build` tasks.
- [codium-shell/scripts/rebrand_cerberus.py](../../codium-shell/scripts/rebrand_cerberus.py) — Overlay transforms and `patches/user/` sync.
- [ide-extensions/moon.yml](../../ide-extensions/moon.yml) — Reference `checks.fingerprint` pattern over gitignored checkouts.
- Upstream Gulp definitions inspected (`VSCODE_QUALITY=stable`, commit `e6468682`): `.vscodium/vscode/build/gulpfile.vscode.ts` and `.vscodium/vscode/build/gulpfile.vscode.win32.ts`.
