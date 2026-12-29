---
title: "Cerberus U-Boat File Icon Theme and Light/Dark Color Themes Design"
description: "Design specification for Cerberus U-Boat Dark, Cerberus U-Boat Light, and Cerberus U-Boat Icons (SVG file-icon theme) bundled inside cerberus-ide and synced via codium-shell."
date: 2026-12-29
keywords:
  - cerberus-ide
  - themes
  - icons
  - u-boat
  - svg
label: spec-cerberus-uboat-theme
---

# Cerberus U-Boat File Icon Theme and Light/Dark Color Themes Design

**Date:** 2026-12-29
**Status:** Accepted
**Location:** `cerberus-ide/themes/uboat/` + `cerberus-ide/package.json` + `codium-shell/scripts/lib.mjs`
**Inspiration:** `__Cerberus U-Boat Icon Theme_ Prototype ZIP__.zip` (`cerberus-uboat-icons` v0.1.0)

## Intent & Lore

Cerberus pairs the **three-headed hound** motif with **U-boat wolfpack (`Rudeltaktik`)** instrumentation: brushed deep-hull steel, sonar/periscope slate tones, stamped bone-silver technical lettering, and crimson target reticles — paired with a warm nautical chart-paper light counterpart. The theme pack translates that prototype aesthetic cleanly into production SVG and JSON assets across both dark and light modes.

## Goals, Non-Goals, and Anti-Goals

### Goals

- Provide **Cerberus U-Boat Icons** (`contributes.iconThemes` id: `cerberus-uboat`) with crisp, centered, transparent-background `16x16` SVGs covering standard languages/configs plus Cerberus monorepo identifiers (`cerberus`, `reflex`, `bench`, `guardian`, `inference`, `cerberus-ide`, `reflex-web`, `codium-shell`, `ide-extensions`, `AGENTS.md`, `moon.yml`, `uv.lock`, `*.myst.md`, `.rl`, `.scip`, `.cypher`), legible on both dark (`#152127`) and light (`#ebe4da`) Explorer sidebars.
- Provide a **Light/Dark Color Theme Combo**:
  - **Cerberus U-Boat Dark** (`label: "Cerberus U-Boat Dark"`, `uiTheme: "vs-dark"`)
  - **Cerberus U-Boat Light** (`label: "Cerberus U-Boat Light"`, `uiTheme: "vs"`)
  tuned for contrast and semantic legibility across Python, TypeScript/TSX, Rust, Cypher/SQL, JSON/TOML/YAML, and Markdown/MyST.
- Ship all themes inside [cerberus-ide/package.json](../../../cerberus-ide/package.json) under `cerberus-ide/themes/uboat/` and ensure `syncExtensionPayload` in [codium-shell/scripts/lib.mjs](../../../codium-shell/scripts/lib.mjs) copies `themes/` into `VSCode-win32-x64/resources/app/extensions/cerberus-ide/`.
- Set U-Boat themes as Cerberus's out-of-the-box defaults across both packaged `Cerberus.exe` and `:dev` profiles via `contributes.configurationDefaults` in [cerberus-ide/package.json](../../../cerberus-ide/package.json) (`workbench.colorTheme`, `workbench.preferredDarkColorTheme`, `workbench.preferredLightColorTheme`, `workbench.iconTheme`), preserving user overrides in `settings.json`.

### Non-Goals

- Implementing a VS Code `productIconTheme` (`.woff` icon font for Activity Bar / sidebar chrome buttons) in this pass.
- Building a separate high-contrast (`hcBlack`/`hcLight`) theme variant beyond `vs-dark` and `vs`.
- Adding new Moon projects or `.extensions/` VSIX builds for the theme alone.

### Anti-Goals

- Bundling opaque, off-center cropped PNGs from the prototype sheet where grid edges clip at 16px.
- Requiring manual `vsce` packaging just to preview color or icon edits.
- Breaking `cerberus-ide:dev` `--extensionDevelopmentPath` or `codium-shell:sync` / `codium-shell:pack-client` extension payloads.

## Approaches Considered

1. **Approach A — SVG-First Themes Inside `cerberus-ide/themes/uboat/` (Selected)**
   - Deterministic Node/ESM SVG generation script builds centered transparent `16x16` (`viewBox="0 0 16 16"`) SVGs from shared hull/bone/crimson/teal primitives alongside a rich dark workbench/token color theme JSON.
   - Zero extra Moon project; copies automatically via `syncExtensionPayload`.
   - Sharp at every DPI (`100%`, `125%`, `150%`, `200%`).
2. **Approach B — Cleaned Prototype PNGs Inside `cerberus-ide`**
   - Chroma-strips grid backgrounds from the ZIP PNGs and fixes broken crops (`cerberus.png`).
   - Rejected because `42px`–`54px` painted raster icons soften heavily when downscaled to `16px` in VS Code's Explorer tree.
3. **Approach C — Separate Standalone Extension Under `ide-extensions/`**
   - Packaged as its own `.vsix`.
   - Rejected for now because `cerberus-ide` already bundles into `Cerberus.exe` and loads instantaneously during `:dev` via `--extensionDevelopmentPath`.

## Palette Specification

Derived from the sampled prototype icons (`reflex.png`, `py.png`, `folder.png`) and Cerberus brand chrome (`#141416`):

### Dark Mode (`Cerberus U-Boat Dark`)

- **Deep Hull Obsidian:** `#0d161b` (primary editor background / deepest well)
- **Submerged Slate:** `#121b20` / `#152127` (sidebar, panel, activity bar)
- **Conning Steel:** `#1c2a30` / `#20282d` / `#2d3940` (tabs, inputs, hover, elevated cards)
- **Gauge Steel Borders:** `#3a474f` / `#444f56` (1px borders, splitters, folder strokes)
- **Instrument Bone & Pewter:** `#e8e3de` (primary foreground), `#cbc4bb` / `#bfbbb5` (secondary text), `#7e7973` / `#707679` (muted / comments)
- **Sonar Crimson:** `#d14d41` / `#b8443a` (active cursor/reticle, active accent, errors)
- **Periscope Phosphor & Brass:** `#7fb3a6` (functions / teal sonar), `#d4a259` (brass warnings / classes / constants), `#9bb88c` (strings / added), `#82a4c2` (types / links)

### Light Mode (`Cerberus U-Boat Light` — Nautical Chart)

- **Chart Paper Ivory:** `#f5f0e8` (primary editor background)
- **Bulkhead Parchment:** `#ebe4da` / `#e2d9cd` (sidebar, panel, activity bar, inactive tabs)
- **Drafting Slate:** `#d5ccbe` / `#c8bfb0` (selection, hover, 1px borders, splitters)
- **Naval Hull Ink:** `#162228` (primary foreground), `#313e45` (secondary text), `#68645e` (muted / comments)
- **Stamped Crimson:** `#a83228` (cursor, errors, active badge/reticle)
- **Chart Ink Accents:** `#1c6358` (functions / teal), `#8f5911` (classes / brass), `#3b6932` (strings), `#24557a` (types / links)

## Architecture & Interfaces

- **Generated SVG Asset Pipeline (`cerberus-ide/scripts/generateUboatIcons.mjs`):**
  - Pure, deterministic generator building centered transparent `16x16` SVGs with dark hull backing/strokes (`#1c2a30` fills + `#3a474f` rims or dark outline frames on pale glyphs) so icons pop cleanly on both Dark (`#152127`) and Light (`#ebe4da`) sidebars, plus `"light"` overrides in `uboat-icon-theme.json` if any borderless icon needs darker strokes on Light.
  - Runnable via `npm run generate:themes` in `cerberus-ide/` and verified by Vitest.
- **Icon Theme Manifest (`cerberus-ide/themes/uboat/uboat-icon-theme.json`):**
  - Declares `hidesExplorerArrows: false`, `file`, `folder`, `folderExpanded`, `rootFolder`, `rootFolderExpanded`, `fileExtensions`, `fileNames`, `folderNames`, and `folderNamesExpanded` mapping every Cerberus monorepo subsystem folder and file type cleanly, ensuring every `iconPath` resolves to an existing SVG under `./icons/`.
- **Color Themes (`uboat-dark-color-theme.json` & `uboat-light-color-theme.json`):**
  - Paired dark (`vs-dark`) and light (`vs`) workbench `colors` + `tokenColors` + `semanticHighlighting: true` + `semanticTokenColors`.
- **Packaging & Delivery:**
  - `cerberus-ide/package.json` adds `"Themes"` to `categories`, declares `Cerberus U-Boat Dark` and `Cerberus U-Boat Light` in `contributes.themes`, declares `cerberus-uboat` in `contributes.iconThemes`, and sets `contributes.configurationDefaults` (`"workbench.colorTheme": "Cerberus U-Boat Dark"`, `"workbench.preferredDarkColorTheme": "Cerberus U-Boat Dark"`, `"workbench.preferredLightColorTheme": "Cerberus U-Boat Light"`, `"workbench.iconTheme": "cerberus-uboat"`).
  - `syncExtensionPayload` in `codium-shell/scripts/lib.mjs` recursively copies `cerberus-ide/themes/` to `extensions/cerberus-ide/themes/` when present (tested in `codium-shell/scripts/lib.test.mjs`).

## Verification Strategy

- **Vitest (`cerberus-ide`):** Validate JSON schemas of both color themes (`uboat-dark-color-theme.json`, `uboat-light-color-theme.json`) and `uboat-icon-theme.json`, verify `contributes.themes`, `contributes.iconThemes`, and `contributes.configurationDefaults` in `cerberus-ide/package.json`, verify every `iconDefinitions[*].iconPath` resolves cleanly to a non-empty valid `<svg ...>` file with `viewBox="0 0 16 16"`, verify no stale unused SVGs exist, verify Cerberus monorepo folders/files map cleanly, and verify generator output matches disk cleanly.
- **Node Tests (`codium-shell`):** Verify `syncExtensionPayload` copies `themes/` recursively alongside `package.json` and `dist/extension.cjs`.
- **Live & Docs Checks:** Run `moon run cerberus-ide:typecheck cerberus-ide:test cerberus-ide:build codium-shell:tests`, `codium-shell:sync`, and docs checks before committing.
