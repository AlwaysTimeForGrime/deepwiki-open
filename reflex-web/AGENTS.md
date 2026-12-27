# reflex-web — agent rules

> Before making any UI, CSS, or layout change in reflex-web, read and
> follow `DESIGN.md`.

Thin viewer for the reflex graph service. Rendering, inspection, and
Cypher execution only — **no business logic, AST, or graph-building
concerns belong here**; data shape, schema, and query semantics are
owned by `reflex-analyzers` / the service. Keep the UI replaceable.

## Stack & constraints

- deck.gl + vendored `vendor/gpu-graph` (rebuild with `npm run build`
  in `vendor/gpu-graph` after editing its `src/`; `dist/` is
  gitignored but required by `tsconfig.app.json` paths).
- `.tsrx` components + shared store in `src/state.ts`. Zero new
  runtime dependencies — native Web APIs only (localStorage,
  IndexedDB, Blob downloads, ResizeObserver).
- Verify: `npm run typecheck` (`tsrx-tsc --noEmit -p tsconfig.app.json`)
  and `npx vitest run`. Live check via CDP `evaluate_script` on
  `http://localhost:5199` — synthetic KeyboardEvents don't exercise
  React; use `press_key` for real keys.

## Design tokens (do not drift)

- Surfaces: `rgba(10,12,16,0.92)` glass, `backdrop-filter: blur(8-10px)`,
  1px borders `rgba(255,255,255,0.10)` / `#2a3242`, radius 8–10px.
- Text: `#e6ebf2` primary, `#cfd8e3` body, `#8a93a3` secondary,
  `#6d7889` dim. Accents: `#58a6ff`/`#5a8fd6` focus, `#7fb3e8` links,
  gold for pins/spotlight.
- `font-variant-numeric: tabular-nums` on all telemetry/counts.
- Thin dark scrollbars on EVERY scrollable element (`scrollbar-width:
  thin`, `scrollbar-color: #2a3242 transparent`, webkit thumb/track) —
  including `textarea`, `pre`, `table` containers.

## Layout rules

- Three equal full-viewport workspace views — `Graph | Table | JSON` —
  driven by the single `activeView` binding in `state.ts` and the
  `#cy-views` switcher in `CypherDrawer.tsrx`. Never reintroduce a
  permanent bottom-drawer results pane; the drawer is the query
  console only.
- `body.ws-data` hides `#graph`/`#minimap`/`#tip`; `#workspace`
  (`position: fixed`) hosts Table/JSON via portal. Its `top` clears
  the search pill (54px) and its `bottom` tracks `#cypher` height via
  ResizeObserver in `viewer.ts` — keep both in sync if chrome moves.
- Table: `border-collapse: separate` is REQUIRED — `collapse` breaks
  sticky-`th` compositing and rows bleed through the header.
- Suspend WebGL when `activeView !== 'graph'` via
  `viewer.setSuspended()` (renderer skips layer pushes + glow rAF);
  re-apply on viewer rebuild (`renderer.ts`). deck.gl draws on demand —
  never assume a rAF loop is running.

## State & persistence

- `localStorage` (`src/ls.ts`, keys under `reflex.*`): cypher history
  (50, deduped), saved queries, UI prefs (`src/prefs.ts`).
- IndexedDB (`src/snapshotCache.ts`, db `reflex_web_cache`): graph
  snapshots keyed by artifact id, HEAD-validated freshness, write-behind.
- Shareable state lives in `location.hash` (`#v1=`, `src/deepLink.ts`)
  via `setLinkQueryView` — every view/scene/query change must keep it
  updated; boot restores through `applyLink` + `drawerApi`.
