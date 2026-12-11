# Round 8 — module layer, decorators, raises

**Date:** 2026-12-11
**Iteration:** 8
**Tool:** `reflex/structure.py` (one pass, deterministic, `--write` to apply)

## What was added

| element | source | count |
|---|---|---|
| `Module` nodes | file position under its import root | 127 |
| `Module-[:CONTAINS]->File` | module owns its file | 118 |
| `Module-[:CONTAINS]->Module` | package owns its submodules | 116 |
| `Class-[:DECLARES]->Function` | AST span: innermost class, minus closures | 321 |
| `DECORATED_BY` (in-repo) | SCIP occurrence at the decorator name | 1 |
| `DECORATED_BY` (external) | same, `ExternalFunction` via `qualified_name` | 146 |
| `RAISES` (in-repo) | `raise X(...)` → `Class` | 35 |
| `RAISES` (external) | same → `ExternalClass` | 88 |
| `OVERRIDES` | `INHERITS*1..10` + same name, arity, params | 13 |

`Module` names are dotted and derived from the file path, so `bench/AGENTS.md`
has no module and `bench/deepwiki_bench/reflex/structure.py` becomes
`deepwiki_bench.reflex.structure`. `importable` is false where a segment is not
an identifier (`bench/data/tool-experiment/...` fixtures).

## Why a module layer at all

`IMPORTS` is file-to-file, so nothing above a file existed: there was no way to
say "this package owns these files", and no ancestor to aggregate on. The layer
is a forest, not a tree — 11 roots — because `bench/` contains several source
roots (`deepwiki_bench`, `deepwiki_bench_cli`, `tests`) plus fixture directories
that are their own packages. That is a property of the corpus, measured, not a
modelling choice.

## Structure, not labelling

`Class-DECLARES->Function` exists because the graph was file-centric: a method
and its class were siblings under the same `File`, with no edge between them.
Span containment decides membership, and a function nested inside another
function is a closure, not a method, so it is excluded. Physical containment
(`File-CONTAINS->Function`) is unchanged — `CHUNK_OF`, path lookups and every
writer depend on it.

`OVERRIDES` is the second half: a member is overridden when an ancestor along
`INHERITS` declares the same name with the same arity and parameter names.
Tightening from name-only to signature did not change the count (13 before, 13
after) — on this corpus the loose query had no false positives.

## Diagnostics that paid for themselves

The writer reports owners that exist in the AST but not in the graph. That
surfaced one such function, `run_config.py:46 __post_init__`, whose node carries
`line_number = 41`. The offset is exactly the size of the uncommitted edit to
that file: **`bench.scip` is older than the working tree**, so node line numbers
in that file are shifted. Everything else resolved.

Two smaller checks, both reported per run:

- `decorated_by written 147/147` — every collected decorator edge matched its
  owner and target. The earlier `152/147` came from re-running against stale
  edges, not from the query.
- `raises written 123/125` — the two unmatched rows are the two in-repo raises
  inside that one stale-index function.

## Limitations

- `ExternalClass` is keyed by short name because `INHERITS` created those nodes
  before SCIP qualified names were available. A raised `x.Error` and an
  inherited `y.Error` merge. `ExternalFunction` does not have this problem:
  decorators merge on `qualified_name` when the symbol yields one.
- `DECORATED_BY` targets are `ExternalFunction` even when the decorator is
  really a class (`@dataclass`). The symbol says "callable", not which kind.
- Decorators on a function whose file has no SCIP document are absent. Eight of
  126 files are missing from `bench.scip`, and all eight are `reflex/` — the
  index predates that package. `reflex/` therefore contributes no nodes, chunks,
  imports or calls to the graph at all.
- `RAISES` covers `raise` only — not implicit re-raises of caught exceptions,
  and not exceptions raised by calling a function that raises.

## Next

- `Module` is not yet used by retrieval or analytics; the natural use is
  `Module`-level rollups of `CALLS`/`RAISES` (which packages raise, which are
  called across package boundaries).
- Rebuild `bench.scip` before the next structural pass, then re-run the node
  pipeline: the working tree has drifted from the index (shifted line numbers in
  `run_config.py`) and `reflex/` is absent from the graph entirely.
