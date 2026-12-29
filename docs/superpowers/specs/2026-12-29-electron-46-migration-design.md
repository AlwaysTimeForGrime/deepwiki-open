# Cerberus Shell Electron 46 / Chromium 160 Migration Design

**Status:** Approved (user resolutions `1A`, `2B`, `3A`, `4B` incorporated)
**Date:** 2026-12-29
**Scope:** Reproducible migration of Cerberus's VSCodium desktop shell (`1.143.18695`) from `Electron 43.7.7` (`Chromium 150.0.7871.250`, `Node 24.21.0`) to `Electron 46.0.0-beta.8` (`Chromium 160.0.8195.45`, `Node 26.15.1`, Node ABI `154`), orchestrated declaratively through `codium-shell`, Moonrepo, and `cerberus-ide`.

---

## 1. Intent & Context

Cerberus validated runtime feasibility via a throwaway dev spike (`spike/electron-46` inside `.vscodium/vscode`, branched from `cerberus-1.143.18695-base` `e4ad3fb9`):
- `Electron 46.0.0-beta.8` booted with `Chrome/160.0.8195.45` and `Node 26.15.1` (`modules: 154`).
- All 18 native `.node` addons compiled and loaded cleanly once bundled `node-gyp` was updated to `13.2.0` (Visual Studio Build Tools 2026 support), `ForceImportBeforeCppProps` pointed at [no_spectre.props](../../../codium-shell/overlays/no_spectre.props), and `node-pty/scripts/post-install.js` restored `conpty.dll` and `OpenConsole.exe`.
- Three VS Code main-process files required Electron 46 API updates:
  - [encryptionMainService.ts](../../../.vscodium/vscode/src/vs/platform/encryption/electron-main/encryptionMainService.ts) (sync `safeStorage` -> `*Async` equivalents)
  - [browserViewMainService.ts](../../../.vscodium/vscode/src/vs/platform/browserView/electron-main/browserViewMainService.ts) (`clipboard.write` -> `ClipboardItem`)
  - [nativeHostMainService.ts](../../../.vscodium/vscode/src/vs/platform/native/electron-main/nativeHostMainService.ts) (async `Clipboard`/`ClipboardItem` + `'electron application/osclipboard;format="..."'` + removal of `contentTracing.enableHeapProfiling()`)

This design governs **reproducible distribution**: promoting that experiment into an isolated staged verification pipeline first, proving E43 -> E46 secret migration and packaged runtime/extension parity, and then performing a one-way atomic promotion into `codium-shell` verified from a clean bootstrap.

---

## 2. Goals, Non-Goals & Anti-Goals

### Goals
- Verify **`SecretStorage` E43 -> E46 continuity** (E43 daily-driver backup writes nonce in disposable `--user-data-dir` -> exits -> E46 reads original ciphertext, durably handles `shouldReEncrypt` without dropping the original value on error, restarts -> E46 reads again) before packaging.
- Keep Electron target selection (`version`, `arch`, `msBuildId`, `nodeAbi`, `nodeGypVersion`, checksum manifest path) **declarative** inside `codium-shell`.
- Enforce **clean bootstrap reproducibility (`1A`)**: isolated staging tree and promoted clean build must both reproduce cleanly from `codium-shell:bootstrap` -> `codium-shell:build` without borrowing mutable spike artifacts or wiping sibling `VSCode-*` directories.
- Enforce **fail-closed build & verification gates**: fail immediately on missing or wrong-ABI `.node` modules, missing `conpty.dll` / `OpenConsole.exe`, missing extension payloads, or stale cache hits that mask absent artifacts.
- Run **4 automated regression gates** (`ABI/native-module load`, `runtime smoke matrix`, `SecretStorage E43 -> E46 migration + restart persistence`, and `5-extension activation + Python LSP probe`) against staged `.vscodium/VSCode-win32-x64-e46/` first, then promote atomically (`2B`: unconditional overlays + `git revert` + E43 binary backup) and prove reproducibility with a clean rebuild into `.vscodium/VSCode-win32-x64/`.

### Non-Goals
- Building a dual-version Electron 43/46 compatibility toggle (`2B`: one-way atomic promotion; rollback via `git revert` + backed-up `VSCode-win32-x64-e43-backup`).
- Dropping upstream `VSCodium` commit `822731d026fbdad499a488542b56c96c08e9e68d` or rebasing VS Code's `1.143.18695` fork base.
- Supporting 32-bit (`ia32` / `armv7l`) architectures.

### Anti-Goals
- Borrowing pre-built `node_modules` / `.build` artifacts from the spike to pass staging or clean-rebuild checks.
- Using broad `rm -rf vscode-* VSCode-*` deletion patterns in build scripts (`dev/build.sh`) that can destroy staged or backed-up runtimes.
- Running slow Python/Pylance/private-extension probes inside `cerberus-ide:tests` or `root:tests`, or silently counting skipped private extensions as passing.

---

## 3. Architectural Decisions (Resolved)

| Decision | Resolution | Summary |
| --- | --- | --- |
| Bootstrap & Isolation | **1A** — Clean isolated bootstrap | Clean reproducible bootstrap from `codium-shell:bootstrap` with cleanup scoped strictly to the target build root (no broad `VSCode-*` deletion); both `node-gyp@13.2.0` `package.json` and `package-lock.json` kept in sync so `npm ci` passes cleanly. |
| Rollback Strategy | **2B** — One-way atomic promotion | Unconditional Electron 46 overlays under `codium-shell/overlays/patches/user/`; rollback uses `git revert` + backed-up `VSCode-win32-x64-e43-backup`. No dual-version patch selector. |
| SecretStorage Continuity | **3A** — E43 -> E46 migration mandatory | Cross-version test (`E43 writes -> E46 reads -> safe re-encrypt -> E46 restarts & reads`); `BaseSecretStorageService` / `EncryptionMainService` preserves original ciphertext until replacement write succeeds. |
| Extension & LSP Verification | **4B** — Separate packaged gate + profiles | Keep `cerberus-ide:tests` fast & CI-independent. Add standalone `codium-shell:verify-packaged` verifying 5 extensions (`cerberus-ide`, `ms-python.python`, `vscode-python-envs`, `pylance`, `native-preview`), live LSP symbol request via unrestricted bundled LSP (`TypeScriptTeam.native-preview` on `.ts` probe + Python document/project detection without bypassing Pylance's host license check), zero `Blocked vscode-file request` worker errors, and two explicit profiles: `public-ci` (explicit `SKIPPED` report when private `.vsix` absent) vs. `release` (hard `FAIL`). |

---

## 4. Architectural Invariants

1. **Isolation Invariant:** Staged verification under `.vscodium/stage-e46/` (clean bootstrapped/patched `vscode` + `VSCode-win32-x64-e46`) **must not share mutable output directories** (`out-build`, `out-vscode-min`, `.build`, `node_modules`, or `VSCode-win32-x64`) with daily-driver packaging unless independently validated.
2. **Scoped Cleanup Invariant:** `.vscodium/dev/build.sh` and `codium-shell` cleanup rules remove only explicit targets inside the active build root and never glob-delete sibling `VSCode-*` directories (`VSCode-win32-x64-e43-backup`, `VSCode-win32-x64-e46`).
3. **Fail-Closed Artifact Invariant:** Build/fingerprint and packaging steps must verify physical presence and target ABI of every required runtime artifact (`.node` binaries, `conpty.dll`, `OpenConsole.exe`, `cerberus-ide`, `ide-extensions` payload when `release` profile) and fail closed when absent — a cached Moon task must never mask missing artifacts.

---

## 5. Technical Design

### 5.1 Declarative Electron Manifest & Clean Overlay Structure (`codium-shell`)
1. **`codium-shell/electron.json`:** Single declarative source of truth:
   ```json
   {
     "version": "46.0.0-beta.8",
     "arch": "x64",
     "msBuildId": "",
     "nodeAbi": "154",
     "chromeMajor": "160",
     "chromeVersion": "160.0.8195.45",
     "nodeVersion": "26.15.1",
     "nodeGypVersion": "13.2.0",
     "checksumsFile": "overlays/checksums/electron-46.0.0-beta.8.txt"
   }
   ```
2. **`codium-shell/overlays/checksums/electron-46.0.0-beta.8.txt`:** Exact SHA-256 manifest from Electron `v46.0.0-beta.8` synced to `build/checksums/electron.txt`.
3. **Reproducible `build/npm/gyp` & Build Script Patches (`codium-shell/overlays/patches/user/`):**
   - `02-electron-46.patch`:
     - `.npmrc` (`target="46.0.0-beta.8"`, `arch="x64"`, `ms_build_id=""`)
     - `build/checksums/electron.txt`
     - `build/npm/gyp/package.json` + synchronized `build/npm/gyp/package-lock.json` (`node-gyp@^13.2.0` so `preinstall.ts` / `npm ci` succeeds cleanly with VS 2026 BuildTools)
     - `src/vs/platform/encryption/common/encryptionService.ts`, `encryptionIpc.ts`, `src/vs/platform/encryption/electron-main/encryptionMainService.ts`, and `src/vs/platform/secrets/common/secrets.ts`: sync `safeStorage` -> `*Async`, expose optional `decryptWithMetadata` returning `{ result, shouldReEncrypt }`, and perform safe re-encryption in `BaseSecretStorageService.get()` only after plaintext decryption succeeds, inside a non-destructive inner `try/catch` so original ciphertext is preserved if replacement storage fails.
     - `src/vs/platform/browserView/electron-main/browserViewMainService.ts` & `src/vs/platform/native/electron-main/nativeHostMainService.ts`: Electron 46 `Clipboard`/`ClipboardItem` + `'electron application/osclipboard;format="..."'` + `clipboard.selection`, and remove deleted `contentTracing.enableHeapProfiling()`.
     - `src/vs/code/electron-main/app.ts`, `src/vs/code/common/vscodeFileRequestPolicy.ts`, & `src/vs/code/test/node/vscodeFileRequestPolicy.test.ts`: Chromium 160 dedicated module web workers (`editorWebWorkerMain.js`, `textMateTokenizationWorker.workerMain.js`) emit `vscode-file:` `webRequest` events with `frame == null`; narrowly authorize requests whose `webContentsId` matches an active window in `getAllWindowsExcludingOffscreen()` and whose `initiatorOrigin === 'vscode-file://vscode-app'` (rejecting any other origin, unknown `webContentsId`, or destroyed frame).
     - Fix any `tsgo-typecheck` / `core-ci` errors surfaced on clean production compilation (e.g., unused `fetcher` in `baseIssueReporterService.ts` caused by `undo_telemetry.sh`).
   - Build-root isolation & `npm ci` hardening inside `.vscodium` patch/config (`dev/build.sh` scoped cleanup replacing broad `rm -rf vscode-* VSCode-*`, `prepare_vscode.sh` / `preinstall.ts` ensuring pinned `node-gyp` + `no_spectre.props` + `node-pty/scripts/post-install.js`).

### 5.2 Moonrepo & `codium-shell` Task Graph
- `codium-shell:doctor`: Validates VS BuildTools (`18`/2026 or MSVC C++), Node (`24.18.0`), Python, Git Bash, Rust, `7z`, and LongPaths.
- `codium-shell:rebuild-native`: Rebuilds root `node_modules` native `.node` addons against `electron.json` headers under `ForceImportBeforeCppProps=no_spectre.props`, runs `node-pty/scripts/post-install.js`, and fails closed if any `.node` or `conpty.dll` / `OpenConsole.exe` fails or is missing.
- `codium-shell:stage-e46`: Cleanly bootstraps VSCodium source + applies Cerberus overlays/patches inside isolated `.vscodium/stage-e46/`, runs `npm ci`, `node-pty` / native rebuild, production `gulp core-ci` (`tsgo-typecheck` + `esbuild-out-build` + `esbuild-vscode-min`) + `gulp vscode-win32-x64-min`, outputs `.vscodium/VSCode-win32-x64-e46/`, applies `rebrand_cerberus.py` + `cerberus-ide` + `ide-extensions` sync strictly inside the stage tree.
- `codium-shell:verify-packaged`: Standalone parameterized regression gate runner (`--exe`, `--profile public-ci|release`, optional `--e43-exe` for Gate 3 cross-version `SecretStorage` test) executing Gates 1–4.
- `codium-shell:build` / `codium-shell:pack-client`: Promoted reproducible pipeline writing `.vscodium/VSCode-win32-x64/Cerberus.exe` with fail-closed artifact checks in `computeClientFingerprint` (`lib.mjs`) verifying `.node` + `conpty.dll` + `cerberus-ide` payload before reporting cache readiness.

### 5.3 Four Automated Regression Gates
All four gates run cleanly without mutating user `%APPDATA%\Cerberus` settings (always using isolated temp `--user-data-dir`):
1. **Gate 1 — Fail-Closed ABI & Artifact Audit:**
   - Spawns `<exe>` with `ELECTRON_RUN_AS_NODE=1`, asserts `process.versions.electron === electron.version`, `chrome === electron.chromeVersion`, `node === electron.nodeVersion`, `modules === electron.nodeAbi` (`"154"`), verifies every `.node` file in `resources/app/node_modules/` loads without error, and verifies `conpty.dll` + `OpenConsole.exe` exist.
2. **Gate 2 — Packaged Runtime Smoke Matrix:**
   - Extension Host stays alive (`cerberus.cerberus-ide` active), Webview `navigator.userAgent` includes `Chrome/160.0.8195.45` with `acquireVsCodeApi().postMessage` round-trip, Integrated Terminal (`node-pty` / ConPTY) resolves positive OS `processId`, `FileSystemWatcher` (`@parcel/watcher`) triggers `onDidCreate`, and clipboard write/read round-trips cleanly.
3. **Gate 3 — `SecretStorage` E43 -> E46 Migration & Persistence:**
   - Pre-promotion & cross-version mode (`--e43-exe` supplied): (a) Electron 43 `Cerberus.exe` stores nonce in a disposable temp `--user-data-dir` and exits `0`; (b) Electron 46 `Cerberus.exe` starts on the same temp `--user-data-dir`, reads and asserts the original secret (exercising `decryptStringAsync` + `shouldReEncrypt` durability); (c) Electron 46 restarts cold on the same `--user-data-dir` and reads the secret again cleanly.
   - Single-binary persistence mode (`--e43-exe` omitted): two sequential Electron 46 launches sharing a temp `--user-data-dir` verify write -> restart -> read.
4. **Gate 4 — Extensions, Live Unrestricted LSP & Worker Log Audit:**
   - **Pre-existing Pylance baseline limitation:** `ms-python.vscode-pylance` (`2026.4.102`) activates cleanly on both E43 (`43.7.7`) and E46 (`46.0.0-beta.8`), but its proprietary `server.bundle.js` enforces a Microsoft Visual Studio / VS Code host license restriction and exits `1` under non-Microsoft forks (leaving `Python Language Server.log` empty and `executeDocumentSymbolProvider` returning `undefined` on both E43 and E46). Gate 4 **never** spoofs or bypasses this check.
   - Verifies clean activation and zero API-proposal errors for all 5 extensions: `cerberus.cerberus-ide`, `ms-python.python`, `ms-python.vscode-python-envs`, `ms-python.vscode-pylance`, and `TypeScriptTeam.native-preview` (under `--profile release`, missing private extension is a hard `FAIL`; under `--profile public-ci`, missing private `.vsix` extensions are explicitly printed as `SKIPPED` and excluded only from the private check while never reported as `PASSED`).
   - Opens disposable `probe.py` (verifying `languageId === "python"` and `ms-python.python` client activation without stalling on Pylance's license-gated server) and disposable `probe.ts` inside `Cerberus.exe`, polling `vscode.executeDocumentSymbolProvider` on `probe.ts` until the bundled unrestricted TypeScript / `TypeScriptTeam.native-preview` LSP returns symbol `cerberusProbe`.
   - Scans `--logsPath` (`main.log`, `renderer.log`, `exthost.log`) for zero missing-API-proposal violations on our 5 extensions **and zero `Blocked vscode-file request` / `Failed to fetch dynamically imported module` worker errors** (proving Chromium 160 TextMate & editor workers run cleanly).

### 5.4 Promotion Sequence & Acceptance
1. Back up daily-driver `.vscodium/VSCode-win32-x64/` -> `.vscodium/VSCode-win32-x64-e43-backup/`.
2. Run **Phase 0** (`SecretStorage` E43 -> E46 continuity in dev against the disposable temp profile).
3. Stage clean bootstrap + minified production build inside `.vscodium/stage-e46/` -> `.vscodium/VSCode-win32-x64-e46/`, pass **Gates 1–4** (`--profile release` + `--e43-exe` pointing to `.vscodium/VSCode-win32-x64-e43-backup/Cerberus.exe`), and **submit staged results to independent `Gemini Carbon (High)` review before promotion**.
4. After Carbon approval, promote configuration/overlays cleanly, execute full clean `codium-shell:bootstrap` -> `codium-shell:build` producing `.vscodium/VSCode-win32-x64/Cerberus.exe`.
5. Re-run **Gates 1–4** (`--profile release`) against the newly rebuilt `.vscodium/VSCode-win32-x64/Cerberus.exe` and clean up `.vscodium/stage-e46/` and `.vscodium/VSCode-win32-x64-e43-backup/` once verified (keeping backup until user confirms keeping it or cleaning up).

---

## 6. Open Implementation Details Left to Builder
- Exact staging path layout and MSBuild/Windows LongPath handling under `.vscodium/stage-e46/` (staying short to avoid 260-char MSBuild path edge cases).
- Ensuring `electron/electron` `SHASUMS256.txt` retrieval for checksum verification during `codium-shell` tooling updates stays deterministic offline from the committed `overlays/checksums/electron-46.0.0-beta.8.txt`.
- Exact IPC channel wiring in `platform/encryption/common/encryptionIpc.ts` for `decryptWithMetadata` (graceful fallback if older mock implementations only implement `decrypt`).
