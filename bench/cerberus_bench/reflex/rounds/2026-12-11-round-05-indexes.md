# Round 5 — schema

**Date:** 2026-12-11
**Iteration:** 5
**Artifact:** `reflex/schema.cypher`

## Question

Do the graph's indexes match how the graph is actually read and written?

## Finding

The inherited schema covers identity well — `Function(name, path, line_number,
occurrence_index)` is unique, as is `Class` — but every writer resolves nodes by
`(path, line_number)`. Because `name` is the leading column of the identity
index, that lookup cannot use it:

```
+NodeByLabelScan | f:Function | 1206 rows | Fused in Pipeline 0
+Filter          | f.path = ... AND f.line_number = ...
```

So each of the 1,487 `CALLS`, 423 `INSTANTIATES`, 1,618 `CHUNK_OF` and 3,578
`CALLS_EXTERNAL` writes was scanning the label. The new labels were worse off:
`Chunk` and `ExternalFunction` had no index at all, so `write_chunks` and
`lsp_calls` MERGEs scanned their whole label.

## Change

Applied by `reflex/schema.cypher`:

| object | purpose |
|---|---|
| `function_location` — `Function(path, line_number)` | caller/callee resolution |
| `class_location` — `Class(path, line_number)` | `INSTANTIATES` resolution |
| `chunk_identity` — unique `(path, chunk_index)` | `write_chunks` MERGE |
| `chunk_start` — `Chunk(path, start_line)` | context export by span |
| `external_function_identity` — unique `qualified_name` | `lsp_calls` MERGE |

## Result

Plan after: `NodeIndexSeek RANGE INDEX f:Function(path, line_number)`.

300 node lookups by `(path, line_number)`:

```
with index      3 ms
without index 199 ms
```

66x. All objects `ONLINE`.

## Why it matters

- Re-running any writer is now index-bound rather than scan-bound; the earlier
  "~40 s rebuild" was dominated by scans, not by SCIP or the AST join.
- It removes a whole class of future confusion: a slow pipeline phase that is
  actually missing schema looks like a slow algorithm.

## Note

The schema is checked in as Cypher rather than created ad hoc in a script, so a
fresh database can be brought to the same state in one command.
