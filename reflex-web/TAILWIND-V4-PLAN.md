# Tailwind v4 migration plan — reflex-web

## Why

Replace the ~1,854-line hand-rolled `<style>` block in `index.html` with
Tailwind v4 (CSS-first, Rust scanner via `@tailwindcss/vite` + Lightning CSS).
Goal is maintainability and a real design-token system — **not** a visual
redesign. Every phase must keep the existing e2e geometry/hit-target tests
green; those are the visual-regression guard.

## Current state (measured)

- CSS: 1,854 lines inside `index.html` `<style>` — 48 id selectors,
  126 class selectors, 23 custom properties, 3 `!important`, 0 media
  queries, 0 keyframes.
- JSX: ~163 `className` sites across 7 UI files —
  `ViewerPanel.tsrx` 85, `CypherDrawer.tsrx` 33, `NodeInfo.tsrx` 26,
  `LayoutIsland.tsx` 5, `CmdPalette.tsrx` 6, `SearchBar.tsrx` 5,
  `HelpModal.tsrx` 3, `ContextMenuIsland.tsx` 4.
- Third-party state hooks that must keep working:
  radix `data-state`, cmdk `[data-highlighted]` / `[data-disabled]`,
  `.rail-handle[data-resize-handle-active]` (react-resizable-panels).
- E2E selectors that must remain stable: `#panel`, `#cypher`, `.cy-head`,
  `.tabbar`, `.tab`, `.rail-handle`, `.ctx-item[data-*]`, `.sc-count`,
  `button.expand-btn`. **Ids stay; classes used as test hooks stay or get
  migrated selectors deliberately.**
- Dynamic classes already use the
  `[...].filter(Boolean).join(' ')` pattern — keep it, no `clsx` needed.

## Strategy: hybrid incremental (recommended over big-bang)

| Option | Verdict |
|---|---|
| A. Big-bang rewrite of all 163 sites | Rejected — one giant visual-drift PR, unreviewable |
| B. Pipeline + tokens now, migrate leaf→root per PR | **Chosen** — each PR independently verifiable |
| C. Tailwind pipeline but keep all hand CSS | Rejected — pays the cost, gets none of the benefit |

## Phases

### Phase 0 — Baseline (½ day)

1. Add a Playwright visual-baseline spec: screenshot Graph / Table / JSON
   workspace views + rail + palette at fixed viewport, saved to
   `e2e/__screenshots__/`. Not pixel-diff gating — a human-diffable
   reference so visual drift is *visible*, not silent. (Existing specs
   already cover geometry; this covers aesthetics.)
2. Extract `<style>` block → `src/styles/app.css`, imported from
   `viewer.ts` (`import './styles/app.css'`). No rule changes — pure move.
   Verify `npm run dev` + `npm run build` + e2e green.

### Phase 1 — Pipeline + tokens (½ day)

1. `npm i -D tailwindcss @tailwindcss/vite`; add plugin to `vite.config.ts`.
2. `app.css` becomes:

   ```css
   @import 'tailwindcss';
   @source '../**/*.{ts,tsx,tsrx}';   /* tsrx is not auto-detected reliably */
   @theme { /* map the 23 custom props: --color-accent, --surface-glass, … */ }
   @layer legacy { /* the extracted 1,854 lines, verbatim */ }
   ```

3. **Cascade order is the critical detail:** Tailwind v4 layers are
   `theme, base, components, utilities`. Put legacy CSS in
   `@layer components` (not unlayered — unlayered beats *all* layers and
   would make utilities unable to override migrated components).
4. Define `@theme` tokens mirroring existing custom properties so
   utilities like `bg-surface`, `text-dim`, `border-line`,
   `text-accent` produce identical values. Design tokens in AGENTS.md
   must not drift — the `@theme` block becomes their canonical home;
   update AGENTS.md to point at it.
5. `@utility` entries for patterns utilities can't express cleanly:
   scrollbar styling (all scrollables — Tailwind has no scrollbar
   utility), `.glass` surface, `::view-transition` rules, third-party
   overrides (radix/cmdk/sonner).

### Phase 2 — Leaf components (1–2 days, one PR each or batched)

Migration order, smallest blast radius first:

1. `HelpModal.tsrx` (3 sites) — smoke test for the pattern.
2. `ContextMenuIsland.tsx` (4) — keep `[data-highlighted]` variants as
   `data-[highlighted]:` utilities.
3. `CmdPalette.tsrx` (6) — cmdk attribute selectors → arbitrary variants.
4. `SearchBar.tsrx` (5).
5. `NodeInfo.tsrx` (26) — mid-size, good stress test for `@utility`.

Per component: replace `className` values with utilities, **keep every
`id` and every class that e2e or JS queries** (`.tabbar`, `.cy-head`,
`.rail-handle`, `.ctx-item` — either keep the class as a hook or update
the spec deliberately in the same PR). Delete the now-dead legacy rules.
Run vitest + playwright after each.

### Phase 3 — Structural components (2–3 days)

6. `LayoutIsland.tsx` (5 sites but resize-handle geometry is JS-coupled —
   likely the component that keeps the most `@utility`/component CSS).
7. `ViewerPanel.tsrx` (85 sites — the big one; tabs, filter controls,
   slicers, debug rows).
8. `CypherDrawer.tsrx` (33 sites + the `#ws-*` portal subtree; the
   ViewTransition/Activity wrappers just landed — migrate around them,
   don't churn them).

### Phase 4 — Cleanup (½ day)

- Delete `@layer legacy` entirely; `app.css` = tailwind import + `@theme`
  + `@utility` + residual un-migratable rules (scrollbars, view
  transitions, third-party overrides, complex descendant selectors that
  genuinely need to stay as component classes).
- Grep for orphaned classes; knip won't catch CSS — manual audit.
- Update AGENTS.md design-tokens section to reference `@theme`.
- Final gate: `moon run reflex-web:tests` + format + typecheck + lint.

## What does NOT migrate (deliberate)

- **Ids** (`#cypher`, `#panel`, `#ws-bar`, …) — layout hooks, JS
  `getElementById`, e2e selectors. They keep their CSS where it's
  structural (positioning context); utilities handle the rest.
- **Structural/descendant selectors** with no utility equivalent
  (`.a .b .c`, complex `:has()` chains) — stay as named component classes
  inside `@layer components`. Tailwind doesn't forbid hand CSS; it just
  stops being the *only* option.
- **Scrollbar styling, `::view-transition`, radix `data-state` internals**
  — `@utility` or plain CSS; Tailwind can't express them.
- **No JS config file** — v4 is CSS-first; `tailwind.config.js` is not
  created.

## Risks

| Risk | Mitigation |
|---|---|
| Visual drift in glassmorphism (blur, borders, radii) | Phase-0 screenshot baseline + per-PR e2e; tokens map 1:1 from existing custom props |
| `.tsrx` files not scanned → missing utilities | Explicit `@source` directive in Phase 1; verify generated CSS contains a known utility |
| Legacy layer beating utilities (or vice versa) | Legacy in `@layer components`; utilities win by design — audit each migrated component for rules that *depended* on winning |
| E2E selector breakage | Ids/test-hook classes preserved by rule; spec updates only in deliberate, same-PR changes |
| tsrx + Tailwind class extraction edge cases (template literals, `.filter(Boolean).join`) | Scanner is regex-based — it handles these; spot-check generated CSS per component |
| Scope creep into redesign | Anti-goal stated above; token values copied verbatim from current custom props |

## Effort

Roughly 4–6 days of careful work across ~8 PRs. Phases 0–2 are low-risk
and deliver the token system + pipeline; Phase 3 is where the bulk of
className churn lives.

## Open questions for review

1. Screenshot baseline spec — worth it, or are the geometry specs enough?
2. `.tsrx` `@source` glob — confirm path depth (`src/ui/*.tsrx` vs
   recursive) during Phase 1.
3. Should `app.css` live in `src/styles/` or stay co-located with
   `viewer.ts`? (Leaning `src/styles/` — matches `src/` layering.)
