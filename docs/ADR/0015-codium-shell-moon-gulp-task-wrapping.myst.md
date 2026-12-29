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

- **Status:** Accepted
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

Chosen option: **Option 1 — Wrap Upstream `gulp vscode-win32-x64-min-packing` Under `codium-shell:pack-client` With `checks.fingerprint`**. Using `vscode-win32-x64-min-packing` (rather than hand-copying `out-vscode-min/`) eliminates NLS metadata and V8 compile-cache drift while skipping `vscode-min-prepack`, `--reset-vscode`, and Rust `build_cli.sh`, and automatically restores prebuilt `cerberus-tunnel.exe`, cleared `controlUrl`, `cerberus-ide`, and `ide-extensions:sync` unpacked VSIXs. Note that upstream `tsgo-typecheck` is only an internal sub-task of `core-ci` in `gulpfile.vscode.ts` (and clean upstream VSCodium patches carry pre-existing `tsgo` diagnostics in `nativeManagedSettingsService.test.ts` and `baseIssueReporterService.ts`), so `codium-shell` standardizes on `pack-client` (`esbuild-bundle-win32-x64-min` + packing) rather than adding a failing `typecheck` wrapper.

## Design Invariants

1. **Boundary between Moon and Gulp:** Moon remains the sole user-facing task runner and cross-project dependency/cache layer (`moon run codium-shell:*`). Gulp is only invoked as an implementation detail inside upstream directories that already ship a `gulpfile` (`.vscodium/vscode/` and `.extensions/src/vscode-python/`). No `gulp` dependency is added to `cerberus-ide/`, `reflex-web/`, or root `package.json`.
2. **Authoritative full build stays intact:** `codium-shell:build` (`./dev/build.sh -s`) remains the clean full-distribution task (Rust CLI, Inno updater, full built-in extension pack, policies, full clean `VSCode-win32-x64/`). Incremental Gulp-backed bundling lives on `codium-shell:pack-client` (`gulp vscode-win32-x64-min-packing`).
3. **Gitignore-aware fingerprinting (`checks.fingerprint`):** Because `/.vscodium/` is gitignored, `codium-shell:pack-client` declares `checks: [{ check: "fingerprint", script: "node scripts/cli.mjs fingerprint pack-client", hash: "stdout" }]` hashing `codium-shell/overlays/**`, `.vscodium/vscode` `HEAD` + dirty/untracked source files (excluding `.build/`, `out*/`, `cli/target/`, `cli/openssl/`), `.nvmrc` Node version, and binary/bundle presence without hashing mutable output bytes directly inside the input fingerprint.
4. **Preserve bundled extensions, tunnel binary, & overlays:** `codium-shell:pack-client` restores prebuilt `cerberus-tunnel.exe`, clears `extensionsGallery.controlUrl`, syncs `cerberus-ide` (`syncExtensionPayload`), and runs `ide-extensions:sync` right after packing so `VSCode-win32-x64` stays immediately launchable with `moon run cerberus-ide:launch`.

### Consequences

- **Good:**
  - Cuts workbench/overlay rebuild latency by skipping Rust CLI (`cargo build` for `cerberus-tunnel`/OpenSSL), built-in extension recompilation, and full source resets when untouched.
  - Gives `codium-shell:pack-client` Moon cache hits when no `.vscodium/vscode/src` or `codium-shell/overlays` changes occurred.
  - Preserves Moon as a single consistent interface across the whole monorepo (`docs/`, `bench/`, `reflex/`, `cerberus-ide/`, `reflex-web/`, `codium-shell/`, `ide-extensions/`).
- **Bad / Risks:**
  - Couples `codium-shell:pack-client` to the upstream VS Code Gulp task name `vscode-win32-x64-min-packing`, which must be re-verified across VSCodium `upstream.json` bumps.

### Confirmation

1. `moon run codium-shell:tests` verifies `readBuildEnvFile`, `computeClientFingerprint`, and `overlays/patches/` sync.
2. `moon run codium-shell:pack-client` packs `VSCode-win32-x64/` cleanly, restores `cerberus-tunnel.exe`, `product.json` (`controlUrl: ""`), `cerberus-ide`, and all 4 unpacked extensions (`Built-in` view present in `workbench.desktop.main.js`), and hits Moon cache on an immediate second invocation.

## Implementation Layout

```text
codium-shell/moon.yml
  ├── pack-client      ──▶ fingerprint(vscode/src + overlays + output presence)
  │                         └─▶ syncUserPatchesInPlace -> gulp vscode-win32-x64-min-packing
  │                         └─▶ restore cerberus-tunnel.exe + rebrand + syncExtensionPayload + ide-extensions sync
  └── build (existing) ──▶ full ./dev/build.sh -s (Rust CLI + clean distribution)
```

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
