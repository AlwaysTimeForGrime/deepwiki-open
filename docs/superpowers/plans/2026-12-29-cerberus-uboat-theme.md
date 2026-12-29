# Cerberus U-Boat File Icon Theme and Light/Dark Color Themes Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build and wire the **Cerberus U-Boat Icons** SVG file-icon theme (`cerberus-uboat`) plus the paired **Cerberus U-Boat Dark** (`vs-dark`) and **Cerberus U-Boat Light** (`vs`) color themes inside `cerberus-ide`, set them as defaults via `contributes.configurationDefaults`, and sync `themes/` into `Cerberus.exe` via `codium-shell`.

**Architecture:** A deterministic Node ESM generator (`cerberus-ide/scripts/generateUboatIcons.mjs`) writes centered transparent `16x16` SVGs under `cerberus-ide/themes/uboat/icons/` and emits `uboat-icon-theme.json`, paired with hand-authored dark and light workbench/token themes (`uboat-dark-color-theme.json`, `uboat-light-color-theme.json`). `cerberus-ide/package.json` registers all three contributions and `contributes.configurationDefaults`, and `syncExtensionPayload` in `codium-shell/scripts/lib.mjs` recursively copies `themes/` into `VSCode-win32-x64/resources/app/extensions/cerberus-ide/`.

**Tech Stack:** Node ESM, SVG `1.1` (`viewBox="0 0 16 16"`), VS Code Theme/Icon JSON schemas, Vitest (`cerberus-ide`), `node:test` (`codium-shell`), Moonrepo.

**Spec:** [docs/superpowers/specs/2026-12-29-cerberus-uboat-theme-design.md](../specs/2026-12-29-cerberus-uboat-theme-design.md)

## Global Constraints

- Do not ship cropped or opaque-background raster PNGs; every icon in `cerberus-ide/themes/uboat/icons/` must be a centered transparent SVG with `viewBox="0 0 16 16"`.
- No new Moon project or standalone VSIX build; ship directly inside `cerberus-ide/` and keep `moon run cerberus-ide:dev`, `cerberus-ide:launch`, and `codium-shell:pack-client` working seamlessly.
- All color themes must follow the exact U-Boat Dark (`#0d161b` editor, `#121b20`/`#152127` sidebar/chrome, `#e8e3de` ink, `#d14d41` sonar crimson) and U-Boat Light (`#f5f0e8` editor, `#ebe4da`/`#e2d9cd` bulkhead, `#162228` ink, `#a83228` crimson) palettes from the spec.
- Preserve user `settings.json` overrides cleanly via VS Code's built-in `contributes.configurationDefaults` (`"workbench.colorTheme"`, `"workbench.preferredDarkColorTheme"`, `"workbench.preferredLightColorTheme"`, `"workbench.iconTheme"`).

## Review Focus

- An unmapped or misspelled `iconPath` in `uboat-icon-theme.json` (or missing file under `icons/`) silently breaks Explorer icons in VS Code.
- Pale SVG glyphs without dark steel backing (`#1c2a30` hull fill / `#3a474f` stroke) wash out on `Cerberus U-Boat Light` (`#ebe4da` sidebar).
- Leaving stale unused `.svg` files behind in `icons/` after refactoring the generator bloats the bundled extension.
- `syncExtensionPayload` failing to clear old removed files inside `cerberus-ide/themes/` or failing when an extension test fixture has no `themes/` directory (existing test case in `lib.test.mjs`).
- Non-hex / malformed color strings or missing `tokenColors` / `semanticTokenColors` scopes in `uboat-dark-color-theme.json` or `uboat-light-color-theme.json`.

---

### Task 1: Deterministic U-Boat SVG Generator and `uboat-icon-theme.json`

**Files:**

- Create: `cerberus-ide/scripts/generateUboatIcons.mjs`
- Create: `cerberus-ide/themes/uboat/icons/*.svg`
- Create: `cerberus-ide/themes/uboat/uboat-icon-theme.json`
- Modify: `cerberus-ide/package.json` (add `"generate:themes"` script only in this task; theme contributions happen in Task 3)
- Test: `cerberus-ide/src/themes.test.ts`

**Interfaces:**

- Produces `cerberus-ide/themes/uboat/uboat-icon-theme.json` conforming to `vscode://schemas/icon-theme`.
- Produces valid transparent `16x16` (`viewBox="0 0 16 16"`) SVGs in `cerberus-ide/themes/uboat/icons/`.
- Produces `cerberus-ide` script `npm run generate:themes`.

- [ ] **Step 1: Write failing Vitest contract test for the SVG icon theme**

Create `cerberus-ide/src/themes.test.ts` asserting:

- `themes/uboat/uboat-icon-theme.json` exists and parses cleanly with `file`, `folder`, `folderExpanded`, `rootFolder`, `rootFolderExpanded`, `iconDefinitions`, `fileExtensions`, `fileNames`, `folderNames`, and `folderNamesExpanded`.
- Every key in `iconDefinitions` points to a real `.svg` file starting with `<svg` and containing `viewBox="0 0 16 16"`, with zero opaque full-bleed background rects (`16x16`) blocking transparency.
- Zero orphaned `.svg` files exist in `themes/uboat/icons/` unreferenced by `iconDefinitions`.
- Cerberus monorepo entries resolve cleanly (`reflex`, `bench`, `guardian`, `inference`, `cerberus-ide`, `reflex-web`, `codium-shell`, `ide-extensions` in `folderNames` and `folderNamesExpanded`; `moon.yml`, `AGENTS.md`, `uv.lock`, `pyproject.toml`, `.gitignore` in `fileNames`; `py`, `ts`, `tsx`, `rs`, `rl`, `scip`, `cypher` in `fileExtensions` and `myst.md` in `fileNames`/`fileExtensions` — note VS Code `fileExtensions` supports compound suffixes such as `"myst.md"` cleanly).

- [ ] **Step 2: Run test to verify it fails**

Run: `npm --prefix cerberus-ide run test -- src/themes.test.ts`
Expected: FAIL because `uboat-icon-theme.json` and `icons/*.svg` do not exist yet.

- [ ] **Step 3: Write `cerberus-ide/scripts/generateUboatIcons.mjs` and generate SVGs + `uboat-icon-theme.json`**

Implement deterministic SVG builders in `cerberus-ide/scripts/generateUboatIcons.mjs`:

- Shared hull/steel/bone/crimson/teal palette constants matching the spec.
- Clean icon families:
  - **Wolfpack & Cerberus emblems (`cerberus.svg`, `cerberus-open.svg`, `reflex.svg`, `graph.svg`):** Centered three-point / hound geometric emblem for Cerberus root folders, crimson sonar crosshair reticle (`#d14d41` center + bone rings `#cbc4bb` inside `#1c2a30` bezel) for `reflex/` & `reflex-web/`, and connected node constellation for `.rl`/`.scip`/`.cypher`.
  - **Naval bulkhead folders (`folder*.svg` & `*-open.svg`):** Chamfered U-boat steel plate hull (`#1c2a30` closed / `#152127` open with `#3a474f` riveted rim + crisp centered micro-glyph or colored indicator stripe per monorepo subsystem: `src`, `tests`, `docs`, `bench`, `guardian`, `inference`, `cerberus-ide`, `reflex-web`, `codium-shell`, `ide-extensions`, `scripts`, `config`, `.git`, `.vscode`, `.venv` / `node_modules`).
  - **Document & language badges (`file.svg`, `py.svg`, `ts.svg`, `tsx.svg`, `js.svg`, `rs.svg`, `go.svg`, `cpp.svg`, `cs.svg`, `json.svg`, `yaml.svg`, `toml.svg`, `md.svg`, `myst.svg`, `agents.svg`, `moon.svg`, `pyproject.svg`, `lock.svg`, `cargo.svg`, `docker.svg`, `git.svg`, `env.svg`, `sql.svg`, `db.svg`, `sh.svg`, `html.svg`, `css.svg`, `svg.svg`, `png.svg`, etc.):** Cut-corner naval log plate (`#1c2a30` fill + `#3a474f` border — readable on both `#152127` dark and `#ebe4da` light sidebars) with recognizable geometric glyphs / vector marks (`<= 2`–`3` clean strokes or bold geometric monogram).
- Clean existing stale `.svg` files before writing so `icons/` stays exact, write `cerberus-ide/themes/uboat/uboat-icon-theme.json`, and wire `"generate:themes": "node scripts/generateUboatIcons.mjs"` in `cerberus-ide/package.json`.

- [ ] **Step 4: Run generator and Vitest test**

Run: `npm --prefix cerberus-ide run generate:themes && npm --prefix cerberus-ide run test -- src/themes.test.ts`
Expected: PASS cleanly (zero missing SVG paths, zero unused SVGs, all Cerberus monorepo mappings present).

---

### Task 2: Paired Light & Dark U-Boat Color Themes (`uboat-dark-color-theme.json` & `uboat-light-color-theme.json`)

**Files:**

- Create: `cerberus-ide/themes/uboat/uboat-dark-color-theme.json`
- Create: `cerberus-ide/themes/uboat/uboat-light-color-theme.json`
- Modify: `cerberus-ide/src/themes.test.ts` (add color-theme validation tests)

**Interfaces:**

- Produces `"Cerberus U-Boat Dark"` (`type: "dark"`, `semanticHighlighting: true`) and `"Cerberus U-Boat Light"` (`type: "light"`, `semanticHighlighting: true`).

- [ ] **Step 1: Expand `cerberus-ide/src/themes.test.ts` with failing tests for both color themes**

Assert in `src/themes.test.ts`:

- Both `uboat-dark-color-theme.json` and `uboat-light-color-theme.json` exist, set `semanticHighlighting: true`, declare expected `type` (`"dark"` vs `"light"`), define `editor.background` (`#0d161b` / `#f5f0e8`), `sideBar.background` (`#121b20` or `#152127` / `#ebe4da`), `editorCursor.foreground` (`#d14d41` / `#a83228`), `activityBar.background`, `statusBar.background`, `terminal.background`, valid `#RRGGBB` / `#RRGGBBAA` hex color values across all `colors`, non-empty `tokenColors`, and `semanticTokenColors`.
- Compute relative luminance contrast ratio between `editor.foreground` and `editor.background` in both themes and assert `>= 7.0` (`AAA` readability).

- [ ] **Step 2: Run test to verify it fails**

Run: `npm --prefix cerberus-ide run test -- src/themes.test.ts`
Expected: FAIL because both color theme JSON files do not exist yet.

- [ ] **Step 3: Author `uboat-dark-color-theme.json` and `uboat-light-color-theme.json`**

Author comprehensive VS Code workbench `colors`, TextMate `tokenColors`, and `semanticTokenColors` matching the spec's dark obsidian/steel/bone/crimson palette and light chart-paper/parchment/naval-ink/crimson palette across UI chrome, diffs/git decorations, terminal ANSI 16 colors, brackets, and Python/TS/Rust/Cypher/Markdown scopes.

- [ ] **Step 4: Run Vitest tests**

Run: `npm --prefix cerberus-ide run test -- src/themes.test.ts`
Expected: PASS cleanly (valid hex values, `>= 7.0` contrast on both Dark & Light, all assertions green).

---

### Task 3: Register Contributions + Defaults in `cerberus-ide` & Recursive `themes/` Sync in `codium-shell`

**Files:**

- Modify: `cerberus-ide/package.json`
- Modify: `cerberus-ide/moon.yml` (ensure `themes/**/*` and `scripts/**/*` are in `@group(sources)` / inputs for caching)
- Modify: `cerberus-ide/src/themes.test.ts`
- Modify: `codium-shell/scripts/lib.mjs`
- Modify: `codium-shell/scripts/lib.test.mjs`

**Interfaces:**

- `cerberus-ide/package.json` contributes:
  - `categories`: `["Themes", "Other"]`
  - `contributes.themes`: Dark (`Cerberus U-Boat Dark`, `vs-dark`) + Light (`Cerberus U-Boat Light`, `vs`)
  - `contributes.iconThemes`: `id: "cerberus-uboat"`, `label: "Cerberus U-Boat Icons"`
  - `contributes.configurationDefaults`: sets `workbench.colorTheme`, `workbench.preferredDarkColorTheme`, `workbench.preferredLightColorTheme`, `workbench.iconTheme`.
- `syncExtensionPayload({ repoRoot, appRoot })` in `codium-shell/scripts/lib.mjs`: recursively copies `cerberus-ide/themes/` into `extensions/cerberus-ide/themes/` (replacing stale `themes/` cleanly when present; no-op on `themes/` if directory absent).

- [ ] **Step 1: Write failing tests for `package.json` theme contributions/defaults and `syncExtensionPayload` theme copying**

Add assertions to:

- `cerberus-ide/src/themes.test.ts`: validate `package.json` `categories` includes `"Themes"`, all `contributes.themes[*].path` and `contributes.iconThemes[*].path` exist on disk, and `contributes.configurationDefaults` matches the exact theme names/IDs (`"Cerberus U-Boat Dark"`, `"Cerberus U-Boat Light"`, `"cerberus-uboat"`).
- `codium-shell/scripts/lib.test.mjs`: extend `"syncExtensionPayload copies built cerberus-ide extension..."` (or add a dedicated test) verifying `themes/uboat/uboat-icon-theme.json` and `themes/uboat/icons/cerberus.svg` are copied cleanly and pre-existing stale files under destination `themes/` are pruned, while fixture calls without `themes/` still succeed cleanly.

- [ ] **Step 2: Run tests to confirm failures**

Run: `npm --prefix cerberus-ide run test -- src/themes.test.ts ; moon run --force codium-shell:tests`
Expected: FAIL on missing `contributes.themes` / `themes/` copy.

- [ ] **Step 3: Update `cerberus-ide/package.json`, `cerberus-ide/moon.yml`, and `codium-shell/scripts/lib.mjs`**

- Update `cerberus-ide/package.json` with `"Themes"` category, `contributes.themes`, `contributes.iconThemes`, and `contributes.configurationDefaults`.
- Update `cerberus-ide/moon.yml` `fileGroups.sources` to include `"themes/**/*"`.
- Update `syncExtensionPayload` in `codium-shell/scripts/lib.mjs` to copy `themes/` recursively with `fs.cpSync(themesSrc, themesDest, { recursive: true })` after removing any stale `themesDest` when `fs.existsSync(themesSrc)` is true.

- [ ] **Step 4: Run full project checks and sync**

Run: `moon run --force cerberus-ide:typecheck cerberus-ide:lint cerberus-ide:format-check cerberus-ide:test cerberus-ide:build codium-shell:tests && moon run codium-shell:sync && moon run docs:check-agents-size docs:check-generated docs:test-hygiene --force`
Expected: Exit code `0` across all checks, and `.vscodium/VSCode-win32-x64/resources/app/extensions/cerberus-ide/themes/uboat/` contains both color themes, `uboat-icon-theme.json`, and all SVGs cleanly.
