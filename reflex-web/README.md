# reflex-web

Thin WebGL viewer for the [reflex](../bench/cerberus_bench/reflex) graph service
— renders `.ggraph` artifacts on deck.gl via the vendored `vendor/gpu-graph`
engine, with graph inspection, saved-view scenes, fielded search, and a Cypher
query console.

No business logic lives here: data shape, schema, and query semantics are owned
by `reflex-analyzers` / the graph service. See `AGENTS.md` for agent rules and
`DESIGN.md` for the visual/UX contract.

## Stack

- **Rendering:** deck.gl + `@lodge-labs/gpu-graph` (vendored in `vendor/`)
- **UI:** React 19 + `.tsrx` components, zustand + zundo (undoable store),
  radix-ui primitives, react-resizable-panels, sonner toasts
- **Data:** zod-validated service wire schemas, Dexie (IndexedDB) snapshot
  cache, `#v1=` hash deep-links, TanStack Query/Table/Virtual
- **Tooling:** Vite, TypeScript (project references), oxlint (type-aware),
  prettier, vitest + Testing Library + MSW, Playwright

## Layout

```
src/
  viewer.ts          entry point (index.html loads /src/viewer.ts)
  core/              leaf state & types — state.ts (zustand+zundo store),
                     scene.ts, types.ts, ls.ts, prefs.ts, debugInfo.ts,
                     undoKeys.ts, ctxMenuStore.ts, db.ts
  data/              graph model, filters, service/cypher/search, persistence
                     (graph.ts, filters.ts, service.ts, cypher.ts,
                     snapshotCache.ts, deepLink.ts, exporters.ts, schemas.ts,
                     schemaSnapshot.ts, …)
  render/            view-graph build, deck.gl renderer, exploration actions,
                     minimap, canvas context-menu hit-testing
  ui/                .tsrx components + mounts.tsx (createRoot helpers)
e2e/                 Playwright specs (real Chromium, mocked /svc)
scripts/             export_graph.py / export_ggraph.mjs / graph_service.py
                     pipeline, probes/ layout research, dev/ screenshot &
                     CDP helpers
vendor/gpu-graph/    vendored renderer engine (npm run build inside to rebuild)
```

Imports point downward only: `ui → render → data → core`.

## Commands

From the repo root, prefer moon (`moon.yml` wraps these npm scripts with
caching, input hashing, and task deps — `moon run reflex-web:<task>`):

```sh
moon run reflex-web:dev        # vite dev server on :5199
moon run reflex-web:dev-all    # dev + build:watch + preview together
moon run reflex-web:build      # tsc -b && vite build -> dist/
moon run reflex-web:typecheck  # tsrx-tsc --noEmit -p tsconfig.app.json
moon run reflex-web:lint       # oxlint --type-aware
moon run reflex-web:format-check
moon run reflex-web:test       # vitest run (unit + integration, MSW)
moon run reflex-web:test-e2e   # playwright test (real Chromium, mocked /svc)
moon run reflex-web:tests      # vitest then e2e, serialized
moon run reflex-web:svc-graph  # local graph service (:5300, via bench/uv)
moon run reflex-web:export-graph
```

Direct npm equivalents also work inside `reflex-web/`:

```sh
npm run dev          # vite dev server on :5199
npm run dev:all      # dev + build:watch + preview together
npm run build        # tsc -b && vite build
npm run typecheck    # tsrx-tsc --noEmit -p tsconfig.app.json
npm run lint         # oxlint --type-aware
npm run format:check # prettier --check
npm test             # vitest run (unit + integration, MSW-mocked services)
npm run test:e2e     # playwright test (boots its own vite server)
npm run svc:graph    # local graph service — resolves the .rl via graph.json meta
npm run export:graph # regenerate public/graph.json from the bench pipeline
```

### Graph pipeline (moon)

The viewer's data comes from a local `.rl` relate snapshot — gitignored,
regenerate when the bench graph changes:

```powershell
moon run reflex-web:graph-build          # stamped .rl base (heavy, ~10min)
moon run reflex-web:graph-layout         # adds viz coords → reflex-web-layout.rl
moon run reflex-web:graph-export-reflex-web  # → public/graph.json + .ggraph
moon run reflex-web:svc-graph            # serve it on :5300
```

`svc:graph` reads `meta.snapshot` from `graph.json`, so it always serves
the snapshot the viewer actually loaded — no filename to keep in sync.
E2E never needs any of this: `/svc/*` is mocked in the specs.

## Testing

Three tiers, all in CI-able scripts:

- **vitest** (`src/**/*.test.ts(x)`) — pure logic, store/undo transitions, codec
  round-trips, fast-check property tests, MSW-intercepted service calls, Testing
  Library component mounts.
- **Playwright** (`e2e/`) — real-browser invariants the unit tier cannot see:
  canvas hit-testing (`elementFromPoint`), pointer-events pass-through, fixed-px
  rail resize, overlay-label caps after expansion, scene badge sync. `/svc/*` is
  mocked via `page.route`.

## Docs

- `AGENTS.md` — agent rules, stack constraints, design tokens, state/persistence
- `DESIGN.md` — visual identity, layout rules, interaction contract
- `BLOOM_SPEC.md` — Neo4j Bloom feature-parity reference (aspirational scope)
