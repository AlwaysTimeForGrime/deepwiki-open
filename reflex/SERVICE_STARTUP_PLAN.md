# Service Startup Optimization Plan

Reduce `python -m cerberus_bench.reflex.service` time-to-healthy on the
8.7k-node / 50k-edge / 32 MB `.rl` artifact from ~5.1s to ~3.5–4s.

**Scope decision (locked): implement Change 1 only.** Changes 2–4 were
evaluated and rejected — lazy adjacency adds thread/race semantics and a
cold-hit stutter for ~1.5s on a single-user dev server; lazy Cypher maps
and publish-time sidecars add contract surface for ~1s. Revisit only if the
dev loop actually feels slow.

Measured baseline (warm, `uv run --extra test`, this machine):

| Stage | Time |
| --- | --- |
| imports | 0.2s |
| `reference_for_path` (read + sha256) | 0.03s |
| `RelateStore.open` (copy + connect + `read_snapshot`) | ~1.4s |
| `SnapshotCypher` (copy + hash + connect + 2 scans) | ~1.0s |
| `QueryService.__init__` (adjacency index) | ~1.5s |

Scope: `bench/cerberus_bench/reflex/` only. No wire-contract changes — all
existing routes, status codes, and response shapes are preserved.

## Change 1 — Single verified copy, single read-only connection

Today the snapshot bytes are read + sha256'd **three** times and relate is
connected **twice**:

- `RelateStore.reference_for_path` — read + hash (needed, keep)
- `RelateStore.open` — read + hash + temp copy + `relate.connect` +
  `read_snapshot` (two full scans)
- `SnapshotCypher(reference)` — read + hash + temp copy +
  `relate.connect(read_only=True)` + the *same* node scan again + edge scan

Beyond the ~1–1.5s saved, this is structural waste: identical bytes hashed
and scanned twice, two failure modes for the same verification, extra
temp-disk churn. One pipeline removes all of it.

Restructure so `cli/service.py` orchestrates:

1. `reference_for_path` (unchanged — produces `artifact_id`).
2. One verified copy: stream the `.rl` to a `TemporaryDirectory` file while
   hashing; verify `sha256 == artifact_id` (same check `SnapshotCypher`
   already does). Keep the tempdir alive for process lifetime.
3. One `relate.connect(tmp, read_only=True, create="must_exist")` with
   `statement_timeout` set — owned by `SnapshotCypher` as today.
4. `read_snapshot(connection)` on that same connection →
   `GraphSnapshot` → `SnapshotReader` (the `GraphReader`).
   `read_snapshot` already accepts the `_RelateExec` protocol —
   `connection.execute` satisfies it; no adapter changes needed.
5. Build the Cypher maps on the same connection:
   - Node map: **reuse `read_snapshot`'s node scan.** The cleanest path is
     to have `read_snapshot` (or a sibling helper in
     `adapters/relate/snapshot.py`) optionally return the raw
     `elementId → (labels, props)` rows it already fetched, or expose a
     `_scan_nodes(db)`/`_scan_edges(db)` split both callers share. Do NOT
     run `MATCH (n) ...` twice.
   - Edge map: one additional query for
     `elementId(r), type(r), elementId(a), elementId(b)` — needed because
     `read_snapshot`'s edge scan doesn't return the relationship's own
     elementId.
6. Construct `QueryService(graph_reader, artifact_id, cypher_backend)`
   exactly as today.

Implementation shape (suggestion, not mandated): give `SnapshotCypher` a
`from_connection(connection, node_rows, edge_rows)` classmethod or accept
prefetched maps, keeping `SnapshotCypher(reference)` working for tests.
`cli/service.py` keeps ownership of the tempdir + connection lifecycle via
its existing `ExitStack`.

**Thread-affinity note**: relate connections are thread-affine and
`HTTPServer` is single-threaded — one connection serving both `read_snapshot`
at startup and `/cypher` at request time is correct.

Expected saving: ~1–1.5s (one file read+hash, one connect, one node scan,
one edge scan eliminated).

## Rejected alternatives (do not implement)

- **Lazy/post-bind adjacency**: pushes ~1.5s off the critical path at the
  cost of race semantics and a cold-hit stutter on the first traversal
  request. Bad trade for a single-user dev server.
- **Lazy `SnapshotCypher` maps / `warming` 503**: new contract surface for
  ~0.5s after Change 1.
- **Publish-time elementId sidecar**: new artifact-format surface for ~1s;
  `store.open`'s `read_snapshot` still dominates regardless.
- **`uv run`/environment tuning**: cold-start overhead is toolchain, not
  service code.

## Testing

- Existing `test_reflex_service.py` must pass unchanged (contract preserved).
- Add coverage that the shared pipeline produces identical results:
  `/health` counts, `/search`, `/neighbors`, `/path`, `/cypher` (scalar +
  entity + path topology), `/expand`, and artifact-mismatch `409` — the
  existing tests already exercise all of these through `QueryService`;
  add one `main()`-level or pipeline-level test asserting a single
  connection/tempdir services both the reader and the backend (e.g. via
  injected fakes counting `relate.connect` calls == 1).
- Startup smoke: time-to-healthy before/after — target ~3.5–4s warm.

## Verification

```powershell
uv run --project bench -m pytest bench/tests/test_reflex_service.py
# wall-clock time-to-/health before and after
```
