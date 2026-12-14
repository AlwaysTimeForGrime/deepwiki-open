# Reflex review — outstanding issues

Reviewed all 21 modules in `bench/deepwiki_bench/reflex/` plus `schema.md`,
`README.md`, `gds.cypher`, `datapi.graphql`, rounds 01–12,
`docs/graph-pipeline.myst.md`, `docs/python-scip-toolchain.myst.md`, and
`bench/tests/test_structure_registry.py`.

All bugs and correctness findings from the original review are fixed (see git
history on branch `devin`). What remains:

## Design / maintainability

1. **No reaping anywhere.** `nodes`, `chunks`, and `external` are MERGE-only,
   so a rebuild against a shrunken tree leaves stale nodes and orphaned
   `ExternalFunction`s (round 9 needed manual cleanup of 47). Round 12 prescribes
   reaping + content-keyed upserts + "zero where nonzero expected must fail";
   unimplemented. This is the real defect class the review identified
   (partial-re-execution semantics: additive writers, silent zeros) — findings
   1–5 of the original review were small instances of it.

2. **Test coverage is still one file plus receiver/registry tests.**
   `test_structure_registry.py` now covers `subclass_registry` (including the
   owner check) and `test_params_receiver.py` covers receiver stripping. Still
   untested: the SCIP↔AST position join in `calls.py` (now including
   `position_encoding` conversion in `positions.py`), relative-import
   resolution in `imports.py`, LINK/PURITY cypher in `chunks.py`, and
   `context.py`'s scope/uses logic — the parts most likely to drift.

## Follow-ups created by the fixes

3. **`datapi.graphql` is stale.** `scalar_and_nullable` no longer flattens list
   element nullability to `[T!]`, so the committed SDL no longer matches what
   the generator emits. Regenerate against a live graph
   (`python -m deepwiki_bench.reflex.datapi --out .../datapi.graphql`) when
   Neo4j is available; until then the file understates nullability.

4. **`Module.is_package` semantics for parent nodes.** Parent `Module` nodes
   now get `is_package = true` via `coalesce` — correct for namespace parents,
   but a file-backed module whose parents include a *file* module (rare:
   `a/b.py` where `a` is `a.py`? impossible — `a` can't be both) is unaffected.
   Worth a sanity check on the next `structure --write` run that no parent
   overwrote a real `is_package=false`.

## Verified covered, no action needed

- **scip_pb2 gencode/runtime pin** — `ValidateProtobufRuntimeVersion` runs at
  import; `test_structure_registry` imports `structure` → `scip_pb2`, so a
  protobuf bump that breaks the pair fails tests immediately.
