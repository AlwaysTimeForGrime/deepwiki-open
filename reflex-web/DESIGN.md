# DESIGN.md — `reflex-web` Visual & UX Contract

> Companion to `AGENTS.md`. Every UI change, refactor, or feature in
> `reflex-web` must obey these rules without exception. Target environment:
> local-first execution on modest laptop hardware (Ryzen 7 7730U / Vega 8 iGPU),
> deck.gl + `.tsrx` + the standard deps in `package.json` (radix-ui for
> primitives, sonner for toasts, lucide for icons) — no bespoke UI
> reimplementations of what those already provide.

---

## 1. Visual Identity & Tokens

Translucent dark glass shell. High information density, zero visual noise, crisp
edges.

| Token                | Value                                 | Usage                                                        |
| -------------------- | ------------------------------------- | ------------------------------------------------------------ |
| `--bg-canvas`        | `#0a0c10`                             | Base viewport & WebGL canvas clear color                     |
| `--bg-glass`         | `rgba(10, 12, 16, 0.92)`              | Panels, rails, drawers, modals, tooltips                     |
| `--bg-glass-opaque`  | `rgba(10, 12, 16, 0.98)`              | Sticky table headers (`thead th`), context menus             |
| `--bg-control`       | `rgba(255, 255, 255, 0.05)`           | Inputs, textareas, inactive buttons, pills                   |
| `--bg-control-hover` | `rgba(255, 255, 255, 0.10)`           | Hover states on buttons, rows, jump-list items               |
| `--border-subtle`    | `1px solid rgba(255, 255, 255, 0.10)` | Panel edges, dividers, input outlines                        |
| `--border-active`    | `1px solid rgba(96, 165, 250, 0.55)`  | Focus rings, active workspace tabs, active isolation         |
| `--text-primary`     | `#e5e7eb`                             | Headings, active labels, code, JSON keys                     |
| `--text-secondary`   | `#9ca3af`                             | Metadata, telemetry labels, inactive tabs                    |
| `--text-muted`       | `#6b7280`                             | Disabled/filtered-out rows, placeholder text                 |
| `--accent`           | `#3b82f6`                             | Primary executable action (`Run`) only — never state toggles |
| `--status-ok`        | `#22c55e`                             | Connected status dot, copied confirmation                    |
| `--status-warn`      | `#f59e0b`                             | Filtered/hidden neighbor hints, isolated state               |
| `--status-danger`    | `#ef4444`                             | Destructive actions (`clear`, deletes)                       |
| `--fw-primary`       | `500`                                 | Medium weight for primary data (`.nk` names)                 |
| `--scrollbar-thumb`  | `rgba(255, 255, 255, 0.18)`           | Thin dark scrollbar thumb                                    |
| `--scrollbar-track`  | `rgba(10, 12, 16, 0.40)`              | Thin dark scrollbar track                                    |

### Typography

Three text roles — do not let headings, controls, table values, and metadata
compete at the same intensity:

| Role      | Spec                        | Usage                                                                |
| --------- | --------------------------- | -------------------------------------------------------------------- |
| Primary   | 14px / `--fw-primary` (500) | Functions, filenames, important values (NodeInfo title, `.nk` cells) |
| Secondary | 12px regular                | Paths, descriptions, metadata, controls                              |
| Tertiary  | 11px muted                  | Diagnostics, telemetry, shortcuts, hints                             |

- **UI & Labels:** System sans-serif.
- **Telemetry, Counts, IDs, Cypher, JSON, table cells:** Monospace with
  `font-variant-numeric: tabular-nums` (data grids keep the compact 11px mono
  density; the primary role shows as weight, not size, inside them).
- **No decorative gradients, drop-shadow bloat, or rounded pill soup.** Border
  radius: `6px`–`8px` for cards/panels, `4px`–`6px` for buttons/inputs.

### Spacing Scale

4px base — tightly related `4px`, controls in a group `8px`, related groups
`12px`, section separation `16px`, major regions `24px`. Section titles get
`8px` below; `.sect` blocks get `16px` between them.

### Button Hierarchy

Not every control is equally loud:

| Type         | Appearance                                                                                                                            | Purpose                                                                                                         |
| ------------ | ------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------- |
| Primary      | Filled `--accent`                                                                                                                     | `Run`, confirm — executable commands only                                                                       |
| State toggle | `--accent` 14% tint + `--accent-line` border                                                                                          | Active `Graph\|Table\|JSON` segment, open `save` panel                                                          |
| Secondary    | Subtle fill (`--bg-control` + border)                                                                                                 | Default actions (`Pin`, `Frame`, `Hide`, `Unhide`); small clusters use `.btn-soft` (6px radius, `5px 10px` pad) |
| Ghost        | Transparent + `--border-subtle` + secondary text (`.btn-ghost`); borderless hover-fill rows (`.phrase-btn`) + trailing `›` on pickers | Infrequent utilities (`undo`, `snapshot png`, `reset view`, `export`, `import`)                                 |
| Tertiary     | Muted text link                                                                                                                       | Repeated per-row actions (`focus`)                                                                              |
| Destructive  | `--status-danger` text/border (`.btn-danger`)                                                                                         | `clear`, deletes                                                                                                |

### Universal Scrollbars

Apply thin dark scrollbars to **every** scrollable surface — including
`<textarea>`, `<pre>`, table wrappers, left rail, and `NodeInfo`:

```css
scrollbar-width: thin;
scrollbar-color: rgba(255, 255, 255, 0.1) rgba(10, 12, 16, 0.4);
/* + ::-webkit-scrollbar / -thumb / -track equivalents */
```

---

## 2. Layout Architecture

```
┌──────────────┬────────────────────────────────────────────────┐
│              │  [ Top Bar: Ctrl+K Search / Workspace Header ] │
│  Left Rail   ├────────────────────────────────────────────────┤
│  (docked,    │                                                │
│   global     │         Active Workspace Viewport              │
│   filters,   │    (Graph canvas | Table grid | JSON tree)     │
│   Style,     │                                                │
│   Scenes,    ├────────────────────────────────────────────────┤
│   Debug)     │   Cypher Console (collapsed / expanded bar)    │
└──────────────┴────────────────────────────────────────────────┘
```

### Mode Rules

1. **Graph mode (default):**
   - Full-viewport deck.gl WebGL canvas.
   - Left rail docked left; `NodeInfo` floats top-right only when a node/cohort
     is selected. Its bottom edge is constrained above the Cypher drawer
     (`bottom: 56px`, or `46vh + 16px` while the drawer is open) so it never
     covers table columns — content scrolls inside the card instead.
   - Centered floating `search or Ctrl+K commands...` bar at top center.
   - Bottom Cypher drawer collapsible; never overlaps the active query textarea
     with buttons.
2. **Table mode:**
   - Suspend/hide the WebGL render loop (`display: none` + pause draws) while
     active.
   - Full-width, full-height flexed table container sitting strictly between the
     top bar and the Cypher footer (never overlapped by either).
   - Sticky `thead th` must use `--bg-glass-opaque`, `top: 0`, and `z-index: 2`
     so scrolled rows never bleed behind or above the header.
   - Clicking a row's `focus` link switches to Graph, pans/selects the node, and
     spotlights it.
   - Node-valued columns auto-expand into derived `·type` / `·file` / `·line` /
     `·degree` columns; `↑`/`↓` + `Enter` triages rows without a mouse.
3. **JSON mode:**
   - Suspend/hide the WebGL render loop while active.
   - Full-width, full-height monospace JSON viewer with safe recursive parsing
     of stringified JSON payloads.
   - Inline `Copy JSON` + `Export ▾` controls in the workspace toolbar.

---

## 3. Control Ownership Matrix

Every control belongs in one obvious place. Do not duplicate controls across
bars.

| Control / Feature                                                                                                | Canonical Owner                                | Never Put In                                     |
| ---------------------------------------------------------------------------------------------------------------- | ---------------------------------------------- | ------------------------------------------------ |
| Global PRESETS, NODE GROUPS, SLICER, Schema                                                                      | Left Rail (Filter)                             | Floating over canvas                             |
| Expand neighbors, 1-hop, 2-hop, Isolate/Unisolate, Hide, Copy ID/JSON/Cypher, Open in VSCodium, In/Out jump list | NodeInfo (top-right card)                      | Pinned at top of Left Rail                       |
| `Graph \| Table \| JSON` switcher                                                                                | Cypher / Workspace Header                      | Mixed with download buttons                      |
| Export CSV, Export JSON, Snapshot PNG                                                                            | Export ▾ menu in active results toolbar        | Next to JSON view tab as duplicate `json` button |
| Clear isolation × pill                                                                                           | Status bar when isolation is active            | Hidden inside menus                              |
| minimap toggle                                                                                                   | Bottom-right corner or Debug under VIEW header | Unlabeled orphan checkbox under RENDER           |
| `snapshot: hit (idb)`, load, fps, drawn, storage                                                                 | Left Rail (Debug)                              | Floating yellow/sepia overlay over canvas        |

---

## 4. Micro-UX & Readability Rules

- **Cypher `<textarea>`:** Always
  `width: 100%; box-sizing: border-box; min-width: 0; display: block; min-height: 44px; max-height: 180px; resize: vertical;`
  (auto-grows with content up to the cap; manual drag allowed for complex
  queries). Never share a horizontal flex row with Run / history / saved
  controls.
- **Zero Telemetry Duplication:** Do not repeat header counts
  (`X nodes · Y edges`) in a bottom helper footer. Spell out abbreviations
  (`highlighted: 1`, never cryptic `hi 1`). Enforce proper singular/plural
  (`isolated 1 node`, never `1 nodes`).
- **Idle Telemetry Honesty:** When fps reports idle, display `—` for
  `frame p50`, `frame p95`, and `window`. Never show stale millisecond numbers.
- **Hidden Neighbors in NodeInfo:** If a neighbor is hidden by active filters,
  dim/badge it explicitly so counts like
  `0 visible / 2 neighbors (2 hidden by filters)` never contradict
  clickable-looking rows.
- **No Redundant Subtitles:** In NodeInfo, if the subtitle repeats the exact
  title prefixed by its label, show only the concise label
  - relative file path (if available).
- **Long Paths:** Always apply
  `overflow: hidden; text-overflow: ellipsis; white-space: nowrap;` + `gap` on
  neighbor rows so module paths never collide with right-aligned edge badges
  (CONTAINS, CALLS, etc.).
- **Casing convention:** ALL-CAPS + `letter-spacing: 0.05em` (11px, weight 600,
  muted) is reserved for section/panel/column headers (`SCENE`,
  `SEARCH PHRASES`, `TABLE`, `CYPHER`, `F`, `FILE`…). Everything interactive —
  buttons, tabs, dropdowns, placeholders, checkbox labels, action links — is
  sentence case (`Pin`, `Snapshot PNG`, `Save query`, `Focus`). No all-lowercase
  controls anywhere.
- **High-Zoom Graph Readability (zoom >= 2.8):** Prioritize labels for selected,
  hovered, spotlighted, and high-degree nodes; cull colliding pill labels and
  lower background node opacity so clusters stay legible.

---

## 5. Persistence & Keyboard Contract

- **localStorage:** Synchronous UI state (activeView, active rail tab, Cypher
  drawer open/collapsed, query history, saved templates, camera preference).
- **IndexedDB (`reflex_web_cache`):** Heavy graph snapshots only (`hit (idb)`).
- **URL Hash (`#v1=...`):** Shareable/bookmarkable view state.
- **Shortcuts** (disabled when focused in `<input>` / `<textarea>`):
  - `1` / `2` / `3` → Graph / Table / JSON
  - `Ctrl+K` → Command / global search
  - `Ctrl+Enter` → Run Cypher query
  - `Shift+Click` → Shortest path (BFS) between selected node and target
  - `Esc` → Clear selection / close modal or context menu
  - `?` → Toggle keyboard shortcut cheat sheet

---

## 6. Anti-Patterns (Instant Reject)

- ❌ Rendering the deck.gl canvas loop while Table or JSON is active.
- ❌ Floating Ctrl+K search pill overlapping TABLE filter rows.
- ❌ Bottom Cypher drawer overlapping scrollable table rows.
- ❌ Transparent sticky table headers allowing scrolled rows to bleed
  behind/above.
- ❌ Default white browser scrollbars on any element.
- ❌ Duplicate `JSON` / `json` buttons sitting side by side.
- ❌ Every button at the same visual intensity — use the hierarchy classes
  (`.btn-em` / `.btn-ghost` / `.btn-danger`) or plain secondary fill.
- ❌ Hardcoded placeholder/mock data or extra npm dependencies.
