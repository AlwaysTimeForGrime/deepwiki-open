# Styling-system migration plan — reflex-web

## Destination architecture

Three layers, adopted in order of increasing commitment:

1. **Astryx** (`@astryxdesign/core` + theme package) — component + design-token
   foundation. Prebuilt CSS, typed React components, CSS-variable tokens
   (`--color-*`, `--spacing-*`, `--radius-*`). Styling stays `className`/plain
   CSS — **no StyleX build step needed to consume it.**
2. **Tailwind v4** (`@tailwindcss/vite`) — utility styling for our bespoke
   layout surfaces Astryx doesn't cover (CypherDrawer, ViewerPanel, workspace
   views).
3. **StyleX** (`@stylexjs/unplugin`, **already installed & dormant**) — only
   when a concrete `xstyle` override need appears. Flip is a `*.styles.ts`
   file + import away; no config changes.

Agentic tooling (deferred to adoption): `@astryxdesign/cli` devDep, `"astryx"`
npm script alias, `init --features agents` against `reflex-web/AGENTS.md`. The
hosted MCP serves latest docs, not our pinned version — local CLI is the
channel.

## Current state (measured)

- CSS: 1,854 lines inside `index.html` `<style>` — 48 id selectors, 126 class
  selectors, 23 custom properties, 3 `!important`, 0 media queries, 0 keyframes.
- JSX: ~163 `className` sites — `ViewerPanel.tsrx` 85, `CypherDrawer.tsrx` 33,
  `NodeInfo.tsrx` 26, `CmdPalette.tsrx` 6, `SearchBar.tsrx` 5,
  `LayoutIsland.tsx` 5, `ContextMenuIsland.tsx` 4, `HelpModal.tsrx` 3.
- Third-party hooks to preserve inside legacy CSS: radix `data-state`, cmdk
  `[data-highlighted]`/`[data-disabled]`,
  `.rail-handle[data-resize-handle-active]`.
- E2E contract selectors: `#panel`, `#cypher`, `.cy-head`, `.tabbar`, `.tab`,
  `.rail-handle`, `.sc-count`, `button.expand-btn` — keep as literal hooks until
  specs deliberately migrate to `data-testid`/ARIA.
- Dynamic classes use `[...].filter(Boolean).join(' ')` — keep, no `clsx`
  needed.
- StyleX toolchain: `@stylexjs/unplugin` + `@stylexjs/stylex` installed;
  `stylex.vite()` in `vite.config.ts` before `react()`,
  `useCSSLayers {before:['legacy'], prefix:'stylex'}`, `runtimeInjection:false`.
  Provably dormant (gates on stylex imports; `.tsrx` outside transformInclude).
  Verified end-to-end via probe.

## Phase 0 — Evict `<style>` (½ day, zero visual change)

1. Extract the `<style>` block verbatim → `src/styles/legacy.css`, wrapped in
   `@layer legacy { … }`. Import from `viewer.ts`.
2. Add Playwright screenshot baseline spec (Graph/Table/JSON + rail + palette at
   fixed viewport → `e2e/__screenshots__/`) — human-diffable visual reference;
   existing geometry specs remain the hard gate.
3. Verify `dev`/`build`/vitest/playwright all green. This step alone fixes the
   real smell: CSS enters the module graph.

## Phase 1 — Astryx spike (½–1 day, throwaway-able)

1. `npm i @astryxdesign/core @astryxdesign/theme-neutral`.
2. Wrap app in `<Theme>`; bridge our 23 custom props → Astryx token vars where
   names align; override theme tokens for glass surfaces, `#58a6ff` accent,
   radii — goal: glass aesthetic survives or the gap is measured honestly.
3. Swap `HelpModal` controls to Astryx `Button`; `init --features agents` +
   `astryx` script alias.
4. **Decision gate:** if theme fights the glass look or v0.7 churn blocks, bail
   — Astryx becomes optional, Tailwind plan continues standalone. Nothing here
   is load-bearing yet.

## Phase 2 — Tailwind v4 pipeline + tokens (½ day)

1. `npm i -D tailwindcss @tailwindcss/vite`; plugin in `vite.config.ts`.
2. `app.css`: `@import 'tailwindcss'` + `@source` glob covering `*.tsrx` +
   `@theme` mapping design tokens (Astryx vars where adopted, else existing
   custom props verbatim).
3. `@utility` for what utilities can't express: scrollbars, `::view-transition`,
   third-party overrides.
4. Layer order: `legacy` (Phase-0 CSS) < `components` < `utilities` — legacy
   sits in `@layer legacy` so utilities always win on migrated elements.

## Phase 3 — Component migration, leaf → root

Order (by className count, smallest first):

1. `HelpModal.tsrx` (3) — proves the pattern end-to-end.
2. `ContextMenuIsland.tsx` (4) — `data-[highlighted]:` variants.
3. `SearchBar.tsrx` (5), `LayoutIsland.tsx` (5 — resize geometry is JS-coupled;
   expect residual component CSS), `CmdPalette.tsrx` (6).
4. `NodeInfo.tsrx` (26) — stress-tests `@utility` patterns.
5. `CypherDrawer.tsrx` (33 + `#ws-*` portal; migrate around the
   ViewTransition/Activity wrappers, don't churn them).
6. `ViewerPanel.tsrx` (85 — over half the surface; save for last).

Per component: utilities/Astryx props replace classNames; **ids and e2e-hook
classes stay literal**; delete dead legacy rules same PR; vitest + playwright
after each.

## Phase 4 — StyleX decision + cleanup

- If `xstyle` need materialized: author `tokens.stylex.ts`
  (`defineVars`/`defineConsts` over the 23 custom props) +
  `<Component>.styles.ts` files; plugin already live.
- Delete `@layer legacy`; `app.css` = tailwind + theme + residual un-migratable
  CSS (scrollbars, view-transitions, structural selectors that genuinely need to
  stay).
- AGENTS.md design-tokens section → point at canonical token source.
- Final gate: `moon run reflex-web:tests` + typecheck + lint + format.

## What does NOT migrate

- **Ids** — layout/JS/e2e hooks stay.
- **Structural descendant/attribute selectors** with no utility or StyleX
  equivalent — stay as named component classes (StyleX forbids them outright;
  that's why it's deferred, not banned).
- **Scrollbar styling, `::view-transition`, radix/cmdk internals** — `@utility`
  or plain CSS.
- **No `tailwind.config.js`** — v4 is CSS-first.

## Risks

| Risk                              | Mitigation                                                            |
| --------------------------------- | --------------------------------------------------------------------- |
| Visual drift in glassmorphism     | Phase-0 screenshot baseline + per-PR e2e; tokens map 1:1              |
| `.tsrx` not scanned by Tailwind   | Explicit `@source` glob; verify generated CSS                         |
| Layer-order fights                | `legacy` declared first; utilities win by design; audit per component |
| E2E selector breakage             | Hook classes/ids preserved by rule                                    |
| Astryx 0.x churn / theme mismatch | Phase-1 spike is the decision gate; bail cost ≈ 0                     |
| Scope creep into redesign         | Anti-goal: tokens copied verbatim; no visual changes                  |

## Effort

Phase 0–2: ~1.5 days. Phase 3: ~3–4 days across ~6 PRs. Phase 4: ~½ day, plus
whatever the StyleX decision costs. Total ≈ 5–6 days.

## Resolved questions

- ~~Screenshot baseline spec~~ → yes, Phase 0 (cheap insurance for a migration
  whose whole risk is visual drift).
- ~~`app.css` location~~ → `src/styles/` alongside `legacy.css`.
- ~~StyleX timing~~ → toolchain installed & dormant; adopt on first concrete
  `xstyle` need, not before.
