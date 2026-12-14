# Round 6 — inheritance, and a naming defect the analytics exposed

**Date:** 2026-12-11
**Iteration:** 6
**Tool:** `reflex/enrich.py` (extended)

## 1. Name defect, found by GDS

PageRank's top three included `_extract().visit`. 90 nodes carried an enclosing
call in their name: SCIP encodes a nested definition as `outer().inner`, and the
name resolver split only on `/` and `#`.

Fix: after stripping parameter descriptors, take the tail after the last `).`.
Names updated in place from the index (`fix_names.py`), 90 renamed, 0 skipped.

```
Function.name CONTAINS '().'   90 -> 0
GraphQL top pagerank           _extract().visit -> visit
```

## 2. Inheritance

SCIP carries class relationships in `SymbolInformation.relationships`
(`is_implementation`). Two targets:

| target | edges |
|---|---|
| in-repo `Class` | 27 |
| `ExternalClass` (new label) | 71 |

Top bases:

```
BaseModel 27 · Protocol 9 · TypedDict 5 · ModelClient 5 · RuntimeError 4 · DataComponent 3
```

The `ExternalClass` label matters: before this, 154 classes looked parentless.
Now 97 have a parent and 84 genuinely declare none. `max depth` over in-repo
inheritance is 2.

## Verification

Deterministic: a base edge exists only when the SCIP relationship points at a
definition that is either a `Class` node or an external symbol resolved by the
same name resolver. No model, no guessing.

## Impact

- `INHERITS` now exists, so hierarchy depth, dispatch-surface, and "who extends
  `BaseModel`" are answerable.
- `ExternalClass` gives external bases a node instead of dropping them, mirroring
  `ExternalFunction`.
- PageRank, betweenness and similarity are no longer polluted by machine-shaped
  names in their top ranks.

## Cost

Zero API spend.
