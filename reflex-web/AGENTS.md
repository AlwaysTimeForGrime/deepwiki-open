# reflex-web — agent rules

> Before making any UI, CSS, or layout change in reflex-web, read and follow
> `DESIGN.md`.

Thin viewer for the reflex graph service. Rendering, inspection, and Cypher
execution only — **no business logic, AST, or graph-building concerns belong
here**; data shape, schema, and query semantics are owned by `reflex-analyzers`
/ the service. Keep the UI replaceable.

## Stack & constraints

- Editor: `.tsrx` intellisense comes from the `TSRX.tsrx-vscode-plugin`
  extension (a TS-server plugin, `enableForWorkspaceTypeScriptVersions`) and TS7
  checking from `typescriptteam.native-preview` (tsgo) — both recommended in
  `.vscode/extensions.json`. The workspace sets `js/ts.experimental.useTsgo` +
  `js/ts.tsdk.path` → this project's `node_modules/typescript`; CLI typecheck
  remains `tsrx-tsc` regardless of editor state. On Devin Desktop the
  native-preview VSIX must be planted via `scripts/fix_ts7_extension.ps1` (the
  marketplace sweep flags it).
- deck.gl + vendored `vendor/gpu-graph` (rebuild with `npm run build` in
  `vendor/gpu-graph` after editing its `src/`; `dist/` is gitignored but
  required by `tsconfig.app.json` paths).
- `.tsrx` components + shared zustand/zundo store in `src/core/state.ts`.
  Runtime deps are the standard set in `package.json` (radix-ui, TanStack, nuqs,
  sonner, lucide, dexie, zod, …) — prefer them over new hand-rolled equivalents,
  but do not add a dependency for what a few lines already do.
- Verify: `moon run reflex-web:typecheck` / `:lint` / `:format-check` from the
  repo root (or the npm equivalents below), `npx vitest run`, and
  `npm run format:check`. `moon run reflex-web:tests` runs vitest then
  Playwright serialized (parallel runs starve the e2e pair). Live check via CDP
  `evaluate_script` on `http://localhost:5199` — synthetic KeyboardEvents don't
  exercise React; use `press_key` for real keys.
- Graph data pipeline (local `.rl` artifacts, gitignored):
  `moon run reflex-web:graph-build` → `:graph-layout` →
  `:graph-export-reflex-web` → `:svc-graph` (serves :5300; resolves the snapshot
  from `graph.json` `meta.snapshot`). See README "Graph pipeline".

## Design tokens (do not drift)

- Surfaces: `rgba(10,12,16,0.92)` glass, `backdrop-filter: blur(8-10px)`, 1px
  borders `rgba(255,255,255,0.10)` / `#2a3242`, radius 8–10px.
- Text: `#e6ebf2` primary, `#cfd8e3` body, `#8a93a3` secondary, `#6d7889` dim.
  Accents: `#58a6ff`/`#5a8fd6` focus, `#7fb3e8` links, gold for pins/spotlight.
- `font-variant-numeric: tabular-nums` on all telemetry/counts.
- Thin dark scrollbars on EVERY scrollable element (`scrollbar-width: thin`,
  `scrollbar-color: #2a3242 transparent`, webkit thumb/track) — including
  `textarea`, `pre`, `table` containers.

## Layout rules

- Three equal full-viewport workspace views — `Graph | Table | JSON` — driven by
  the single `activeView` binding in `core/state.ts` and the `#cy-views`
  switcher in `ui/CypherDrawer.tsrx`. Never reintroduce a permanent
  bottom-drawer results pane; the drawer is the query console only.
- `body.ws-data` hides `#graph`/`#minimap`/`#tip`; `#workspace`
  (`position: fixed`) hosts Table/JSON via portal. Its `top` clears the search
  pill (54px) and its `bottom` tracks `#cypher` height via ResizeObserver in
  `viewer.ts` — keep both in sync if chrome moves.
- Table: `border-collapse: separate` is REQUIRED — `collapse` breaks sticky-`th`
  compositing and rows bleed through the header.
- Suspend WebGL when `activeView !== 'graph'` via `viewer.setSuspended()`
  (render/renderer.ts skips layer pushes + glow rAF); re-apply on viewer
  rebuild. deck.gl draws on demand — never assume a rAF loop is running.

## State & persistence

- `localStorage` (`src/core/ls.ts`, keys under `reflex.*`): cypher history (50,
  deduped), saved queries, UI prefs (`src/core/prefs.ts`).
- Service Worker + Cache Storage (`vite-plugin-pwa`/Workbox, route in
  `vite.config.ts`): `/graph.json` + `/graph.ggraph` runtime-cached
  NetworkFirst with expiration — freshness revalidates every boot,
  offline falls back to cache. `src/data/snapshotCache.ts` is only the
  page-side fetch/telemetry/eviction shim; pair integrity is enforced by
  `matchesBinaryGraph()` in `graph.ts` at boot.
- IndexedDB (`src/core/db.ts`, db `reflex_web`, `kv` table only): UI prefs
  behind the synchronous `ls.ts` facade.
- Shareable state lives in `location.hash` (`#v1=`, `src/data/deepLink.ts`) via
  `setLinkQueryView` — every view/scene/query change must keep it updated; boot
  restores through `applyLink` + `drawerApi`.

## Source layout

- `src/viewer.ts` — entry point (`index.html` loads `/src/viewer.ts`); wires
  services, panels, and the WebGL viewer.
- `src/core/` — leaf state/types (`state.ts`, `scene.ts`, `types.ts`, `ls.ts`,
  `prefs.ts`, `debugInfo.ts`, `undoKeys.ts`, `ctxMenuStore.ts`, `db.ts`);
  imports nothing above it.
- `src/data/` — graph model, filters, service/cypher/schema/search, persistence
  (`graph.ts`, `filters.ts`, `service.ts`, `cypher.ts`, `snapshotCache.ts`,
  `deepLink.ts`, `exporters.ts`, `schemas.ts` (zod wire), `schemaSnapshot.ts`
  (Schema-panel snapshot), …). Tests live next to their module.
- `src/render/` — view-graph build, deck.gl renderer, exploration actions,
  minimap, context menu (`viewGraph.ts`, `renderer.ts`, `explore.ts`,
  `minimap.ts`, `contextMenu.ts`).
- `src/ui/` — `.tsrx` components plus `mounts.tsx` (all createRoot helpers).
- `e2e/` — Playwright specs; `/svc/*` mocked via `page.route`.
- Imports only point downward (`ui → render → data → core`) — keep it that way;
  a lower layer importing upward is a layering violation.
- `scripts/` — `export_graph.py`/`export_ggraph.mjs`/`graph_service.py`
  pipeline, `probes/` layout research, `dev/` screenshot/CDP helpers.

<!-- ASTRYX:START -->
Astryx v0.7.36 · 180 components
CLI: run every command as `npx astryx <cmd>` (shown below as `astryx ...`).

SETUP (once, in app entry e.g. main.tsx) — without these, components render unstyled:
  import "@astryxdesign/core/reset.css";
  import "@astryxdesign/core/astryx.css";
  reset.css makes the page follow the OS light/dark setting. Existing app whose own colors don't follow it (no light-dark() or prefers-color-scheme): add :where(html:not([data-theme])) { color-scheme: light } after the imports, plus .dark { color-scheme: dark } if it puts .dark on <html>. A <Theme> doesn't change the app's own colors.

WORKFLOW — start every page from a template, never from scratch:

1. `astryx build "<idea>"` — names the template to scaffold from and the parts it lacks.
2. `astryx template <name> <path>` — scaffold it; keep its frame, gap and padding; replace the content.
3. `astryx component <Name>` to read props before using one; `astryx template <Block>` prints a block example to read for a part it lacks. Astryx names differ from other libraries: buttons, badges, tokens and tabs take their text in `label` (Text, Heading and Link take children), booleans start with `is` or `has` (`isOpen`, `isDisabled`), and every input takes `value` and `onChange`.
Changing an existing page? Keep it: skip step 2 and add components inside its sections; read a block example when it helps.
Before you deliver a build, run `astryx doctor --built <dir>`; don't deliver it if it fails.
When asked to share a page as one file, run `astryx experimental export <page.tsx>`: the file opens anywhere and its controls work; `--reverse` gets the source back.

RULES:

- No <div> — components handle all layout and spacing.
- Read `astryx docs layout` before changing a template's frame.
- Dense data = rows (Table, List/Item), not Card-wrapped lists. Badge = counts only.
- Style with component props first, then the xstyle prop / StyleX tokens. No raw hex/px.
- Palettes and custom colors go through the theme, never :root overrides; so does a denser or roomier app, never gap and padding changes page by page. A change to one kind of part (the sidebar, its selected item, the gaps in a form) is a theme change too, not props on one page. Run `astryx theme add <slug>` to import; in code, extend an imported theme to customize it; `theme eject <slug>` only forks source. See `astryx docs theme`.
- SELF-CHECK: re-read the file; replace any className=, style={{…}}, raw <div>/<span>, imported .css/@apply, or hardcoded #hex/px with the component or the xstyle prop + a token.

`astryx help` lists every command. Key ones beyond the workflow:
  search "<query>"   find any component / hook / doc / template
  discover <words>   integrations you could add
  docs <topic>       getting-started, principles, tokens, theme … (`astryx docs` lists all)
  docs cli           commands and API reference
  docs authoring     build an integration package, and every field it holds
  upgrade --from <old version> --apply   run after a dependency bump
To remove this block, run `astryx init --remove-agents`, which removes it from the agent files at the project root and in the folder you run it in; from any other file it leaves, delete everything from ASTRYX:START to ASTRYX:END.
<!-- ASTRYX:END -->
