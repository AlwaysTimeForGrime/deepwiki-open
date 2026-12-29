# Electron 46 / Chromium 160 Migration Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Promote the Electron `46.0.0-beta.8` (`Chromium 160.0.8195.45`, `Node 26.15.1`, ABI `154`) spike into a reproducible, fail-closed, Moon-orchestrated `codium-shell` build, staged into `.vscodium/VSCode-win32-x64-e46` first for 4-gate regression testing (including `E43 -> E46` `SecretStorage` continuity and live Python/Pylance LSP probes) before clean-room promotion to `.vscodium/VSCode-win32-x64/Cerberus.exe`.

**Architecture:** `codium-shell/electron.json` declaratively pins `46.0.0-beta.8`, ABI `154`, `nodeGypVersion: "13.2.0"`, and `overlays/checksums/electron-46.0.0-beta.8.txt`. Unconditional Electron 46 patches (`codium-shell/overlays/patches/user/02-electron-46.patch`) update `.npmrc`, `build/npm/gyp/{package.json,package-lock.json}`, `safeStorage` async decryption with non-destructive `shouldReEncrypt`, async Web `Clipboard`/`ClipboardItem`, `contentTracing`, and `tsgo-typecheck` build hygiene, while `codium-shell/scripts/rebrand_cerberus.py` replaces broad `rm -rf vscode-* VSCode-*` cleanup in `.vscodium/dev/build.sh` with build-root-scoped cleanup. Staged verification compiles and packs inside an isolated `.vscodium/stage-e46/` root into `.vscodium/VSCode-win32-x64-e46`, passes Gates 1–4 via `codium-shell:verify-packaged` (`release` profile), and then promotes to a clean `codium-shell:bootstrap` -> `codium-shell:build` rebuild of `VSCode-win32-x64` re-checked with Gates 1–4.

**Tech Stack:** Electron `46.0.0-beta.8`, Chromium `160.0.8195.45`, Node `26.15.1` (ABI `154`), `node-gyp@13.2.0` + VS 2026 BuildTools + `no_spectre.props`, Gulp (`core-ci`, `vscode-win32-x64-min`), `node:test`, Python `unittest`, Vitest, Moonrepo.

**Spec:** [docs/superpowers/specs/2026-12-29-electron-46-migration-design.md](../specs/2026-12-29-electron-46-migration-design.md)

## Global Constraints

- Target pinning: Electron `46.0.0-beta.8`, Chromium `160.0.8195.45`, Node `26.15.1`, Node ABI `154`, `arch="x64"`, `ms_build_id=""`, `node-gyp@13.2.0`, Windows `x64` only.
- Clean bootstrap reproducibility (`1A`): both `.vscodium/stage-e46` and promoted `.vscodium` must build cleanly from `codium-shell:bootstrap` -> `codium-shell:build` without borrowing mutable spike artifacts; `build/npm/gyp/package.json` and `package-lock.json` must agree for `npm ci`.
- Isolation invariant: staged verification (`stage-e46` -> `VSCode-win32-x64-e46`) must never share mutable output directories (`out-build`, `out-vscode-min`, `.build`, `node_modules`, or `VSCode-win32-x64`) with the daily-driver directory, and `.vscodium/dev/build.sh` must never use broad `rm -rf vscode-* VSCode-*` deletion patterns.
- One-way atomic promotion (`2B`): Electron 46 patches live unconditionally in `codium-shell/overlays/patches/user/`; rollback uses `git revert` + `.vscodium/VSCode-win32-x64-e43-backup`.
- `SecretStorage` continuity (`3A`): must verify `E43 writes -> E43 exits -> E46 reads -> safe re-encrypt -> E46 restarts & reads` on a disposable `--user-data-dir` before overwriting `VSCode-win32-x64`, preserving original ciphertext until replacement write succeeds.
- Packaged extension & CI gate separation (`4B`): keep `cerberus-ide:tests` fast and CI-independent; enforce 5-extension activation + Python LSP probe inside `codium-shell:verify-packaged` with explicit `--profile public-ci` (prints `SKIPPED` for absent private `.vsix`, never `PASS`) vs. `--profile release` (hard `FAIL`).
- Fail closed everywhere: missing `.node`, wrong ABI (`!== "154"`), missing `conpty.dll`/`OpenConsole.exe`, or missing extension payload must fail both `verify-packaged` and `computeClientFingerprint` (`lib.mjs`) so cached tasks never mask missing artifacts.

## Review Focus

- `rebrand_cerberus.py` rewriting `.vscodium/dev/build.sh` must still be idempotent across repeated `codium-shell:sync` runs and leave `codium-shell:test-rebrand` green without breaking upstream upstream/vscodium line anchors.
- `BaseSecretStorageService.get()` handling `shouldReEncrypt` must not enter the destructive outer `catch` block if re-encryption or storage write throws — otherwise VS Code's error handler deletes the user's E43 secret!
- `02-electron-46.patch` must apply cleanly with zero conflicts on a fresh `codium-shell:bootstrap` -> `prepare_vscode.sh` sequence after all upstream VSCodium patches (`patches/*.patch` and `patches/windows/*.patch`) have applied.
- `codium-shell:stage-e46` must isolate `.vscodium/stage-e46/vscode` (including Gulp `buildRoot` destination `../VSCode-win32-x64-e46`) without reading or writing `.vscodium/vscode/out*`, `.vscodium/vscode/.build`, or `.vscodium/VSCode-win32-x64`.
- `verify_packaged.mjs` with `--profile public-ci` must exit `0` when `.extensions/private/` is empty while reporting `[SKIPPED]` (never `[PASS]`) for missing private `.vsix` extensions, whereas `--profile release` must exit non-zero.

---

### Task 1: Preserve E43 Backup, Implement Durable `shouldReEncrypt`, and Verify `E43 -> E46` `SecretStorage` Continuity

**Files:**

- Backup artifact: `.vscodium/VSCode-win32-x64-e43-backup/` (copy of working E43 `.vscodium/VSCode-win32-x64/`)
- Modify (on `.vscodium/vscode` branch `spike/electron-46`):
  - `.vscodium/vscode/src/vs/platform/encryption/common/encryptionService.ts`
  - `.vscodium/vscode/src/vs/platform/encryption/electron-main/encryptionMainService.ts`
  - `.vscodium/vscode/src/vs/platform/secrets/common/secrets.ts`
  - `.vscodium/vscode/src/vs/platform/secrets/test/common/secrets.test.ts`
- Test helper (temporary harness script reused later in Gate 3): `codium-shell/scripts/secret_probe.mjs` + Mocha extension test fixture

**Interfaces:**

- Adds optional `decryptWithMetadata?(value: string): Promise<{ result: string; shouldReEncrypt: boolean }>` on `ICommonEncryptionService` in `encryptionService.ts` and implements it on `EncryptionMainService` in `encryptionMainService.ts`.
- Updates `BaseSecretStorageService.get()` in `secrets.ts` to call `decryptWithMetadata` when present and durably write re-encrypted ciphertext only inside an inner `try/catch` that preserves existing storage if re-encryption fails.

- [ ] **Step 1: Back up the working daily-driver Electron 43 installation**

Run: `Copy-Item -Path C:\Projects\Cerberus\.vscodium\VSCode-win32-x64 -Destination C:\Projects\Cerberus\.vscodium\VSCode-win32-x64-e43-backup -Recurse -Force` (only if `VSCode-win32-x64-e43-backup` does not already exist; verify `.vscodium/VSCode-win32-x64-e43-backup/Cerberus.exe` reports Electron `43.7.7` via `ELECTRON_RUN_AS_NODE=1` `-p "process.versions.electron"`).
Expected: `43.7.7` printed from backup executable, daily driver `.vscodium/VSCode-win32-x64` untouched.

- [ ] **Step 2: Write failing unit tests in `.vscodium/vscode/src/vs/platform/secrets/test/common/secrets.test.ts`**

Add unit tests covering:
- When `_encryptionService.decryptWithMetadata` returns `{ result: 'secret-val', shouldReEncrypt: true }`, `BaseSecretStorageService.get(key)` returns `'secret-val'`, calls `encrypt('secret-val')`, and overwrites storage with the newly encrypted ciphertext.
- When `encrypt` throws during `shouldReEncrypt`, `BaseSecretStorageService.get(key)` STILL resolves to `'secret-val'` and preserves the original ciphertext in `IStorageService` (does not call `remove`).

- [ ] **Step 3: Run VS Code secrets unit test to verify it fails**

Run: `npx --prefix C:\Projects\Cerberus\.vscodium\vscode mocha ...` (via VS Code unit test runner `--run src/vs/platform/secrets/test/common/secrets.test.ts`)
Expected: FAIL because `decryptWithMetadata` and non-destructive `shouldReEncrypt` handling are not implemented yet.

- [ ] **Step 4: Implement `decryptWithMetadata` & safe re-encryption across `encryptionService.ts`, `encryptionMainService.ts`, and `secrets.ts`**

- Add `IDecryptResult { readonly result: string; readonly shouldReEncrypt: boolean }` + optional `decryptWithMetadata?(value: string): Promise<IDecryptResult>` to `ICommonEncryptionService`.
- In `EncryptionMainService`, implement `decryptWithMetadata(value)` returning `safeStorage.decryptStringAsync(bufferToDecrypt)` (`{ result, shouldReEncrypt }`) and have `decrypt(value)` return `(await this.decryptWithMetadata(value)).result`.
- In `BaseSecretStorageService.get()`, if `_type !== 'in-memory' && this._encryptionService.decryptWithMetadata`, decrypt via `decryptWithMetadata`; if `shouldReEncrypt` is true, run `writeEncryptedSecret(key, result, ..., this._logService)` inside a separate `try { ... } catch (reEncryptErr) { this._logService.warn(...); }` so any failure keeps the original ciphertext untouched.

- [ ] **Step 5: Re-run `secrets.test.ts`, transpile `out/`, and run Phase 0 `E43 -> E46 -> E46` `SecretStorage` continuity check**

Run:
1. VS Code unit test runner on `secrets.test.ts` -> PASS.
2. `npm --prefix .vscodium/vscode run transpile-client` -> builds `out/`.
3. Execute two-launch E43 (`VSCode-win32-x64-e43-backup/Cerberus.exe` storing nonce into disposable temp `--user-data-dir`) -> E46 (`.vscodium/vscode/.build/electron/Cerberus.exe` `VSCODE_DEV=1` reading original nonce + testing `shouldReEncrypt` / re-store on restart) -> E46 restart reading again.
Expected: PASS (`E43` encrypted secret decrypted identically in `E46`, persisted across restart).

- [ ] **Step 6: Commit work on `spike/electron-46` inside `.vscodium/vscode`**

Run: `git -C .vscodium/vscode add -A src/vs/platform/ && git -C .vscodium/vscode commit --no-verify -m "feat(electron-46): add async safeStorage decryptWithMetadata and safe re-encryption"`

---

### Task 2: Declarative Electron Manifest, Checksums, `02-electron-46.patch`, and Fail-Closed Helpers (`codium-shell`)

**Files:**

- Create: `codium-shell/electron.json`
- Create: `codium-shell/overlays/checksums/electron-46.0.0-beta.8.txt`
- Create: `codium-shell/overlays/patches/user/02-electron-46.patch`
- Modify: `codium-shell/scripts/lib.mjs`
- Modify: `codium-shell/scripts/lib.test.mjs`

**Interfaces:**

- Produces `codium-shell/electron.json` (`version`, `arch`, `msBuildId`, `nodeAbi`, `chromeMajor`, `chromeVersion`, `nodeVersion`, `nodeGypVersion`, `checksumsFile`).
- Produces helpers in `codium-shell/scripts/lib.mjs`:
  - `readElectronManifest(projectRoot)` -> parsed `electron.json`
  - `syncElectronOverlays({ projectRoot, vscodeDir, manifest })` -> updates `vscode/.npmrc` (`target`, `arch`, `ms_build_id`) and copies checksum file to `vscode/build/checksums/electron.txt`
  - `findNativeAddonDirs(vscodeDir)` -> sorted list of root `node_modules` dirs containing `binding.gyp`
  - `verifyPackagedArtifacts({ appRoot, expectedVersions, checkNodeAbi })` -> fail-closed check verifying every `resources/app/node_modules/**/*.node` loads under `ELECTRON_RUN_AS_NODE=1`, `node-pty/build/Release/conpty/conpty.dll` + `OpenConsole.exe` exist, `cerberus-ide` + `themes/uboat/` exist, and `process.versions.modules === expectedVersions.nodeAbi`.
  - Updates `computeClientFingerprint` so `outputsPresent` fails closed unless packaged `conpty.dll` and `cerberus-ide/dist/extension.cjs` exist cleanly alongside `Cerberus.exe`.

- [ ] **Step 1: Audit `core-ci` (`tsgo-typecheck`) on `.vscodium/vscode` to finalize `02-electron-46.patch`**

Run `npm --prefix .vscodium/vscode run gulp tsgo-typecheck` inside `.vscodium/vscode` on `spike/electron-46` to inspect whether `baseIssueReporterService.ts` (unused `fetcher` from `undo_telemetry.sh`) or any other production source blocks `core-ci`. Fix any blocking `tsgo-typecheck` production errors cleanly inside `.vscodium/vscode` (`02-electron-46.patch` scope) while keeping synchronized `build/npm/gyp/package.json` + `build/npm/gyp/package-lock.json` (`node-gyp@^13.2.0`). Generate clean patch `codium-shell/overlays/patches/user/02-electron-46.patch` via `git -C .vscodium/vscode diff cerberus-1.143.18695-base..HEAD > codium-shell/overlays/patches/user/02-electron-46.patch` (excluding `.npmrc` and `electron.txt` only if `syncElectronOverlays` writes them, OR including them AND keeping `syncElectronOverlays` idempotent — including both `.npmrc`, `electron.txt`, `build/npm/gyp/{package.json,package-lock.json}`, and the 5 `src/vs/` edits makes `prepare_vscode.sh` work standalone!).

- [ ] **Step 2: Write failing tests in `codium-shell/scripts/lib.test.mjs`**

Add unit tests covering:
- `readElectronManifest` parses `codium-shell/electron.json` and rejects missing required keys (`version`, `nodeAbi`, `chromeVersion`).
- `syncElectronOverlays` updates `.npmrc` (`target`, `arch`, `ms_build_id`) and copies `checksumsFile` to `build/checksums/electron.txt` idempotently.
- `verifyPackagedArtifacts` fails closed when `conpty.dll`, `OpenConsole.exe`, or `cerberus-ide/dist/extension.cjs` is missing or when `.node` loader mock returns wrong ABI (`"150"` vs `"154"`).
- `computeClientFingerprint` returns `outputsPresent: false` when `conpty.dll` or `cerberus-ide/dist/extension.cjs` is missing even if `Cerberus.exe` exists.

- [ ] **Step 3: Run `moon run --force codium-shell:test` to verify failures**

Run: `moon run --force codium-shell:test`
Expected: FAIL on missing `readElectronManifest`, `syncElectronOverlays`, and updated `computeClientFingerprint` / `verifyPackagedArtifacts`.

- [ ] **Step 4: Create `codium-shell/electron.json`, `overlays/checksums/electron-46.0.0-beta.8.txt`, `overlays/patches/user/02-electron-46.patch`, and implement helpers in `lib.mjs`**

- [ ] **Step 5: Run `moon run --force codium-shell:test` to verify PASS and commit**

Run: `moon run --force codium-shell:test` -> PASS cleanly.
Commit: `git add codium-shell/electron.json codium-shell/overlays/checksums/ codium-shell/overlays/patches/user/02-electron-46.patch codium-shell/scripts/lib.mjs codium-shell/scripts/lib.test.mjs && git commit -m "feat(codium-shell): declare Electron 46 manifest, overlay patch, and fail-closed artifact checks"`

---

### Task 3: Scoped Cleanup (`dev/build.sh`), Native Rebuild Automation, and Isolated Stage CLI (`codium-shell` + Moonrepo)

**Files:**

- Modify: `codium-shell/scripts/rebrand_cerberus.py`
- Modify: `codium-shell/scripts/rebrand_cerberus_test.py`
- Modify: `codium-shell/scripts/cli.mjs`
- Modify: `codium-shell/moon.yml`

**Interfaces:**

- Updates `rebrand_prepare_vscode` / adds `rebrand_dev_build_and_prepare(text)` in `codium-shell/scripts/rebrand_cerberus.py`:
  - Replaces `rm -rf vscode-* VSCode-*` in `.vscodium/dev/build.sh` with explicit scoped directory cleanup (`vscode-${VSCODE_QUALITY}*` temp dirs) that **never deletes `VSCode-win32-x64-e46` or `VSCode-win32-x64-e43-backup`** and respects `CERBERUS_BUILD_STAGE` / explicit build root.
  - Ensures `prepare_vscode.sh` sets `ForceImportBeforeCppProps` on Windows before `preinstall.ts` / `npm ci` and runs `node build/npm/postinstall` / `node_modules/node-pty/scripts/post-install.js` cleanly so fresh `codium-shell:bootstrap` -> `codium-shell:build` preserves `conpty.dll` + ABI `154`.
- Adds CLI subcommands in `codium-shell/scripts/cli.mjs` and Moon tasks in `codium-shell/moon.yml`:
  - `codium-shell:rebuild-native [--root <vscodeDir>]`: compiles every `binding.gyp` native module under `<vscodeDir>/node_modules` with bundled `node-gyp` (`13.2.0`), `--target=<electron.json.version>`, `--arch=x64`, `--dist-url=https://electronjs.org/headers`, `ForceImportBeforeCppProps=no_spectre.props`, runs `node-pty/scripts/post-install.js`, and verifies all rebuilt `.node` modules load cleanly via `ELECTRON_RUN_AS_NODE=1`.
  - `codium-shell:stage-e46`: creates isolated `.vscodium/stage-e46/` (`clean bootstrap tarball extract -> VSCodium patches + rebrand + 02-electron-46.patch -> npm ci -> rebuild-native -> gulp core-ci & gulp vscode-win32-x64-min -> moves package cleanly to .vscodium/VSCode-win32-x64-e46 -> syncs cerberus-ide + ide-extensions into VSCode-win32-x64-e46`), completely isolated from daily-driver `.vscodium/vscode/` and `.vscodium/VSCode-win32-x64/`.

- [ ] **Step 1: Write failing unit tests in `codium-shell/scripts/rebrand_cerberus_test.py` and `codium-shell/scripts/lib.test.mjs`**

Test that:
- `rebrand_dev_build` eliminates `rm -rf vscode-* VSCode-*` idempotently while keeping build cleanup working for active build targets.
- `rebrand_prepare_vscode` injects Windows Spectre props before `preinstall.ts` / `npm ci` idempotently and ensures `conpty.dll` staging.
- Command-builder helper for `rebuild-native` passes `--target=46.0.0-beta.8`, `--arch=x64`, `ForceImportBeforeCppProps`, and fails on non-zero addon build exit.

- [ ] **Step 2: Run tests to verify failure**

Run: `moon run --force codium-shell:tests`
Expected: FAIL on missing assertions in `rebrand_cerberus_test.py` and `lib.test.mjs`.

- [ ] **Step 3: Implement transformations in `rebrand_cerberus.py` and commands in `cli.mjs` + `moon.yml`**

- [ ] **Step 4: Run `moon run --force codium-shell:tests` to verify PASS and commit**

Run: `moon run --force codium-shell:tests` -> PASS.
Commit: `git add codium-shell/ && git commit -m "feat(codium-shell): add scoped bootstrap cleanup, rebuild-native, and stage-e46 tasks"`

---

### Task 4: Four-Gate Packaged Regression Harness (`codium-shell/scripts/verify_packaged.mjs`)

**Files:**

- Create: `codium-shell/scripts/verify_packaged.mjs`
- Create: `codium-shell/scripts/verify_packaged.test.mjs`
- Create: `codium-shell/scripts/verify_packaged_suite/index.cjs` (Mocha Extension Host + LSP + Webview + PTY + Watcher + SecretStorage probe run inside the target `Cerberus.exe`)
- Modify: `codium-shell/moon.yml` (add `verify-packaged` task running unit tests + CLI)

**Interfaces:**

- CLI: `node codium-shell/scripts/verify_packaged.mjs --exe <path-to-Cerberus.exe> --profile <public-ci|release> [--e43-exe <path-to-e43-Cerberus.exe>]`
- Verifies cleanly:
  1. **Gate 1 (Fail-Closed ABI & Artifacts):** calls `verifyPackagedArtifacts` (`electron.json` version `46.0.0-beta.8`, `chromeVersion: 160.0.8195.45`, `nodeAbi: 154`, all `.node` binaries in `resources/app/node_modules/`, `conpty.dll` + `OpenConsole.exe`, `cerberus-ide`).
  2. **Gate 2 (Runtime Matrix):** launches target `Cerberus.exe` against an isolated temp `--user-data-dir` (preserving `%APPDATA%\Cerberus`), asserts `navigator.userAgent` includes `Chrome/160.0.8195.45` + `acquireVsCodeApi` IPC, `node-pty` terminal spawns positive OS PID, `@parcel/watcher` fires `onDidCreate`, and clipboard write/read round-trips.
  3. **Gate 3 (`SecretStorage` Migration & Persistence):** if `--e43-exe` is provided, launches E43 first on shared disposable `--user-data-dir` to store a nonce -> exits -> launches E46 target on that profile to decrypt + verify persistence across a second E46 restart. Without `--e43-exe`, runs two-launch E46 write -> restart -> read verification.
  4. **Gate 4 (5-Extension Parity, Unrestricted LSP Smoke & Worker Log Audit):** activates `cerberus.cerberus-ide`, `ms-python.python`, `ms-python.vscode-python-envs`, and if installed/required by `--profile`: `ms-python.vscode-pylance` and `TypeScriptTeam.native-preview` (noting Pylance `2026.4.102`'s proprietary `server.bundle.js` exits `1` on non-Microsoft hosts identically on E43 and E46, so Gate 4 verifies clean activation + API proposals without bypassing Pylance's license check); opens `probe.py` (`languageId === "python"`) and `probe.ts` (`export function cerberusProbe(x: number): number { return x + 1; }`), polls `vscode.executeDocumentSymbolProvider` on `probe.ts` until `cerberusProbe` is returned by the unrestricted bundled TypeScript / `TypeScriptTeam.native-preview` LSP, and audits `--logsPath` for zero API-proposal errors across our 5 extensions **and zero `Blocked vscode-file request` / `Failed to fetch dynamically imported module` worker errors**. Under `--profile release`, any missing required extension fails closed (`exit 1`); under `--profile public-ci`, missing private extensions print `SKIPPED (public-ci profile)` explicitly without reporting `PASS`.

- [ ] **Step 1: Write failing unit tests in `codium-shell/scripts/verify_packaged.test.mjs`**

Test CLI option parsing and profile gating rules:
- `evaluateExtensionInventory({ presentIds, profile: "public-ci" })` reports missing `ms-python.vscode-pylance` and `TypeScriptTeam.native-preview` explicitly as `SKIPPED` (never `PASSED`), while missing core `cerberus.cerberus-ide` or `ms-python.python` still fails.
- `evaluateExtensionInventory({ presentIds, profile: "release" })` throws / fails closed on any missing extension out of the 5.

- [ ] **Step 2: Run `node --test codium-shell/scripts/verify_packaged.test.mjs` to confirm RED**

Expected: FAIL because `verify_packaged.mjs` does not exist yet.

- [ ] **Step 3: Implement `verify_packaged.mjs` and `verify_packaged_suite/index.cjs`**

- [ ] **Step 4: Run unit tests (`verify_packaged.test.mjs` + `codium-shell:tests`) to verify GREEN and commit**

Run: `node --test codium-shell/scripts/verify_packaged.test.mjs && moon run --force codium-shell:tests`
Expected: PASS cleanly (`EXIT 0`).
Commit: `git add codium-shell/ && git commit -m "feat(codium-shell): add 4-gate packaged Electron 46 verification harness"`

---

### Task 5: Fix Chromium 160 Worker Request Authorization, Rebuild Staged `VSCode-win32-x64-e46`, Execute Gates 1–4, and Submit to Carbon Review

**Files:**

- Modify (on `.vscodium/vscode` branch `spike/electron-46` -> exported cleanly to `codium-shell/overlays/patches/user/02-electron-46.patch`):
  - `.vscodium/vscode/src/vs/code/common/vscodeFileRequestPolicy.ts` (new pure helper)
  - `.vscodium/vscode/src/vs/code/electron-main/app.ts` (`isAllowedVsCodeFileRequest` delegates to helper)
  - `.vscodium/vscode/src/vs/code/test/node/vscodeFileRequestPolicy.test.ts` (positive + negative regression tests)
- Modify:
  - `codium-shell/scripts/verify_packaged.mjs` & `verify_packaged.test.mjs` (`assertNoBlockedVsCodeFileRequests` log audit + unit tests)
  - `codium-shell/scripts/verify_packaged_suite/index.cjs` (revised Gate 4 contract: 5-extension activation + `probe.py` languageId + `probe.ts` `cerberusProbe` LSP symbol smoke)
- Produces (gitignored staged tree): `.vscodium/stage-e46/` and `.vscodium/VSCode-win32-x64-e46/Cerberus.exe`
- Daily-driver untouched: `.vscodium/VSCode-win32-x64/Cerberus.exe` + `.vscodium/VSCode-win32-x64-e43-backup/Cerberus.exe`

- [ ] **Step 1: Add TDD positive/negative tests (`vscodeFileRequestPolicy.test.ts`) and `assertNoBlockedVsCodeFileRequests` test (`verify_packaged.test.mjs`), observe RED failures, then implement the narrowly scoped worker authorization fix + revised Gate 4 harness (`02-electron-46.patch` regenerated cleanly)**

- [ ] **Step 2: Run unit suites (`vscodeFileRequestPolicy.test.js` + `moon run --force codium-shell:tests` + `moon run cerberus-ide:build ide-extensions:build`) and inspect diff independently**

- [ ] **Step 3: Execute clean isolated stage build `moon run codium-shell:stage-e46`**

Run: `moon run codium-shell:stage-e46`
Expected: Exit code `0` — clean tarball bootstrap -> overlays + updated `02-electron-46.patch` -> `npm ci` -> `rebuild-native` -> minified `gulp core-ci` + `gulp vscode-win32-x64-min` -> `.vscodium/VSCode-win32-x64-e46/Cerberus.exe`, with `.vscodium/VSCode-win32-x64/` and `.vscodium/VSCode-win32-x64-e43-backup/` untouched (SHA-256 verified).

- [ ] **Step 4: Run 4-gate release verification against `.vscodium/VSCode-win32-x64-e46/Cerberus.exe` and submit full staged evidence to `Gemini Carbon (High)` review before Task 6 promotion**

Run: `node codium-shell/scripts/verify_packaged.mjs --exe .vscodium/VSCode-win32-x64-e46/Cerberus.exe --e43-exe .vscodium/VSCode-win32-x64-e43-backup/Cerberus.exe --profile release`
Expected: All 4 gates pass (`EXIT 0`): ABI `154`, all packaged `.node` + `conpty.dll`, `Chrome/160.0.8195.45` Webview IPC, `node-pty` terminal PID, `@parcel/watcher`, clipboard, full `E43 -> E46 -> E46` `SecretStorage` continuity, 5-extension activation + `cerberusProbe` LSP smoke, zero API-proposal errors, and zero `Blocked vscode-file request` worker errors; independent `Gemini Carbon (High)` review approves before Task 6 runs.

---

### Task 6: Promote via Clean Overlay Rebuild (`codium-shell:bootstrap` -> `codium-shell:build`), Re-Verify Gates 1–4, Docs & Clean Finish

**Files:**

- Regenerate/update if indexed: `docs/index.myst.md` (via `moon run docs:generate-llms`)
- Output artifact replaced: `.vscodium/VSCode-win32-x64/Cerberus.exe`

- [ ] **Step 1: Reset `.vscodium/` cleanly and execute promoted clean rebuild**

Close any running `Cerberus.exe` instances, preserve fork history into `.vscodium/VSCode-fork-history/` (a `VSCode-` prefixed dir preserved by `isBootstrapPreservedEntry`), and verify the bundle:
```powershell
New-Item -ItemType Directory -Force .vscodium/VSCode-fork-history | Out-Null
git -C .vscodium/vscode bundle create ..\VSCode-fork-history\cerberus-vscode-fork.bundle spike/electron-46 cerberus-1.143.18695-base
git bundle verify .vscodium/VSCode-fork-history/cerberus-vscode-fork.bundle
```
Then run:
`moon run codium-shell:bootstrap -- --force && moon run codium-shell:build && moon run ide-extensions:sync`
Expected: `build` logs `mode=full`, refuses broad cleanup globs, `verifyPackagedArtifacts` reports `electron=46.0.0-beta.8 ... abi=154`, `.vscodium/VSCode-win32-x64/Cerberus.exe` rebuilt cleanly (`Electron 46.0.0-beta.8`, `Chromium 160.0.8195.45`), and `.vscodium/VSCode-win32-x64-e43-backup/` + `.vscodium/VSCode-fork-history/cerberus-vscode-fork.bundle` are preserved.

- [ ] **Step 2: Run 4-gate release verification (`--profile release`) on promoted `.vscodium/VSCode-win32-x64/Cerberus.exe`**

Run: `node codium-shell/scripts/verify_packaged.mjs --exe .vscodium/VSCode-win32-x64/Cerberus.exe --e43-exe .vscodium/VSCode-win32-x64-e43-backup/Cerberus.exe --profile release`
Expected: Exit code `0` across all 4 gates cleanly matching staged run.

- [ ] **Step 3: Run full CI verification (`cerberus-ide:tests`, `codium-shell:tests`, `public-ci` profile smoke check, docs hygiene, `cz check`)**

Run: `moon run docs:generate-llms && moon run --force cerberus-ide:typecheck cerberus-ide:lint cerberus-ide:format-check cerberus-ide:tests codium-shell:tests docs:check-generated docs:test-hygiene docs:check-agents-size && uv run --project bench python scripts/check_docs_links.py`
Plus verify `--profile public-ci` reports `[SKIPPED]` cleanly when tested against an extension dir without private `.vsix`.

- [ ] **Step 4: Clean `.vscodium/stage-e46/` and `VSCode-win32-x64-e46/` (keeping `VSCode-win32-x64-e43-backup/` until user confirms removal) and commit final docs/test parity**
