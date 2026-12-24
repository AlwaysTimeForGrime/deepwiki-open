# An Idea of How to Structure the Codebase (WIP)

GraphQL API (deferred)
        ↓
CodeGraph / domain queries: symbolAt, callers, blastRadius, ...
        ↓
GraphReader / GraphStore: read a stable view, open or publish a snapshot
        ↓
RelateStore / in-memory working graph
        ↓
CypherDriver: execute, transact, close (Relate path)
        ↓
RelateDB

A stateless program, we are. the "secret sauce" of the system, lies in the integration of all tooling and science that is codeaware, ie: cAST, LSP via Pyrefly or other providers, SCIP, and finally VM execution and third party libraries. That is a remarkably tiny surface area. Issue lies in the integration of these tools and the science behind them, the number of stages and pipeline configuration permutations that alter the final graph.

Now for all other constructs in the program, deals with the core of the system, a stateful system, and the outside world. In essence, we should not care about the implementation of edges of the system, but the seams, at most. Take the following psuedo-code, and I repeat, this is just a demonstration:

```text
bench/cerberus_bench/reflex/
├─ __init__.py
├─ README.md / DESIGN.md
├─ build.py / evidence.py / retrieval.py   # documented module command forwarders to cli/
├─ inspect.py                              # snapshot inspection command forwarder
│
├─ ports/                                  # contracts the app owns
│  ├─ cypher/                              # Cypher25 contract — needed now (legacy stages)
│  │  ├─ driver.py                         # CypherDriver: abstract execute/transact/close
│  │  │                                    #   dialect: ClassVar[str]
│  │  │                                    #   capabilities: CypherCapabilities
│  │  ├─ tx.py                             # CypherTx(ABC)
│  │  ├─ result.py                         # CypherResult: abstract iteration, single(),
│  │  │                                    #   consume(); lazy rows, first-or-None, drain;
│  │  │                                    #   lifetime bound to session/tx
│  │  ├─ record.py                         # CypherRecord(Mapping) — nominal intent
│  │  ├─ dialect.py                        # grammar tags: "cypher25", ...
│  │  ├─ capabilities.py                   # rollback, UNWIND batching, CALL{} — engine
│  │  │                                    #   axis, separate from grammar
│  │  └─ errors.py                         # CypherDriverError, DialectMismatchError,
│  │                                       #   UnsupportedProviderError
│  ├─ graph/
│  │  ├─ reader.py                         # GraphReader — nodes/edges/node/traversal;
│  │  │                                    #   optional base_revision for unstamped builds
│  │  └─ store.py                          # GraphStore.open(SnapshotRef) → GraphReader
│  │                                       # GraphStore.publish(GraphSnapshot,
│  │                                       #   SnapshotTarget) → SnapshotRef (atomic)
│  ├─ pipeline/
│  │  └─ stage.py                          # Stage.run(reader, context) → StageResult
│  ├─ legacy/
│  │  ├─ stage.py                          # LegacyStageDescriptor(dialect, capabilities)
│  │  └─ session.py                        # LegacyDriver/LegacySession — Neo4j-shaped;
│  │                                       #   FROZEN; removed with legacy_cypher/
│  ├─ scip/
│  │  └─ ingestion.py                      # ScipGenerator.generate(root) → ScipIndex
│  │                                       # ScipDecoder.decode(path, root_rebind=...)
│  │                                       #   → ScipIndex
│  ├─ lsp/
│  │  └─ lsp.py                            # request/notify/close
│  ├─ analyzers/
│  │  └─ analyzer.py                       # capture/normalize → claims; binding in app
│  ├─ runtime/
│  │  └─ probe.py                          # trace + signature capture contract
│  ├─ llm/
│  │  └─ client.py                         # optional annotate/audit/judge client
│  ├─ evaluation/
│  │  └─ workspace.py                      # Workspace/WorkspaceFactory — seed view,
│  │                                       #   authored queries, snapshot, close
│  │                                       #   (eval no longer instantiates engines)
│  └─ retrieval/
│     ├─ embedder.py / reranker.py
│
├─ model/                                  # domain types; imports within model only
│  ├─ graph/
│  │  ├─ records.py                        # NodeKey, EdgeKey, Node, Edge, key ctors
│  │  ├─ changes.py                        # Op union — UpsertNode/UpsertEdge/SetProp/DeleteEdges
│  │  ├─ revision.py                       # GraphRevision, GraphSlice
│  │  ├─ snapshot.py                       # GraphSnapshot, SnapshotRef, SnapshotTarget
│  │  ├─ canonical.py                      # canonical ordering — shared by revision
│  │  │                                    #   stamping AND comparison    ← comparison fns
│  │  └─ ontology.yaml                     # ontology with the model   ← resources/
│  ├─ pipeline/
│  │  └─ stage.py                          # StageManifest (including meta_keys), WriteClaim,
│  │                                       # StageResult{ops, meta}, StageContext{root, scip}
│  ├─ evidence/
│  │  └─ evidence.py                       # EndpointRef, EvidenceClaim, EndpointBinding,
│  │                                       #   BoundEvidence, AnalyzerRequest/Artifact,
│  │                                       #   SourceSnapshot           ← analyzers.py
│  ├─ scip/
│  │  └─ index.py                          # ScipIndex — domain records: symbol IDs,
│  │                                       #   roles, ranges, doc identity; NO pb2
│  └─ retrieval/
│     └─ retrieval.py                      # SearchHit, index metadata
│
├─ cypher/                                 # query compilation; model+ports only
│  ├─ compiler.py                          # compile_snapshot(GraphSnapshot) → parameterized stmts
│  │                                       #   batch nodes by labels, resolve endpoints
│  │                                       #   from materialized identities; selected by
│  │                                       #   dialect (Strategy), singledispatch on shape
│  │                                       #   document how to register future dialects here
│  ├─ cypher25.py                          # cypher25 emission          ← publish.write_view
│  └─ idents.py                            # safe_cypher_ident          ← _neo4j.py fn
│
├─ adapters/                               # concrete impls; only provider imports here
│  ├─ relate/                              # all Relate code in one package
│  │  ├─ driver.py                         # RelateDriver, dialect="cypher25" ← relate_session
│  │  ├─ result.py                         # RelateResult — lazy rows, consume() honored
│  │  ├─ record.py                         # RelateRecord row adapter
│  │  ├─ store.py                          # RelateStore(GraphStore)      ← publish_view
│  │  ├─ snapshot.py                       # read_view materialization    ← publish.py
│  │  └─ schema.cypher                     # DDL with the storage it creates ← resources/
│  ├─ legacy/
│  │  └─ cypher_compat.py                   # implements ports/legacy/ over CypherDriver
│  │                                       #   ← relate_session.py inverted;
│  │                                       #   ← _neo4j.open_driver → cli/ wiring
│  ├─ lsp/
│  │  ├─ pyrefly.py                        ← external.py Lsp client
│  │  ├─ replay.py                         # ReplayLsp — playback        ← lsp_script.py
│  │  └─ recording.py                      # RecordingLsp — capture      ← lsp_script.py
│  ├─ analyzers/
│  │  └─ treeloom.py                       ← treeloom_adapter.py
│  ├─ scip/                                # generation, decoding and wire validation
│  │  ├─ pyrefly_index.py                  ← scipgen.py
│  │  ├─ decode.py                         # wire validation → ScipIndex ← validate_index
│  │  └─ pb2/
│  │     ├─ __init__.py
│  │     ├─ scip_pb2.py
│  │     └─ scip_pb2.pyi
│  │   # (extract.py removed — index→node identities is domain, moved to seed.py)
│  ├─ runtime/
│  │  ├─ probe.py / worker.py / tracer.py  ← runtime_probe/_runtime_worker/_tracer
│  ├─ retrieval/                           # wraps cerberus_bench.providers.live_transports
│  │  ├─ embedder.py / reranker.py         ← embed.py/retrieval.py wiring
│  ├─ evaluation/
│  │  └─ workspace.py                      # Relate and OCG workspace implementations
│  └─ llm/
│     └─ openai.py                         # optional
│
├─ helpers/                                # stateless; model+ports only
│  ├─ sources.py                           ←_sources.py
│  ├─ paths.py                             ← paths.py (parents[N] audited for depth)
│  ├─ positions.py                         ← positions.py (protobuf refs → ScipIndex)
│  ├─ results.py                           ← _neo4j.py single_int/single_record
│  ├─ scip.py                              ← nodes.label_of/name_of + stubresolve.parse_symbol
│  ├─ stats.py                             ← stats.py
│  ├─ lsp.py                               ← external.py uri_to_path + pure parsing
│  └─ ast/                                 # pure extraction over AST/ScipIndex
│     ├─ spans.py / calls.py / params.py   ← span_rows / call_rows,call_sites,enclosing,
│     │                                    #   ranges / rows_for
│     ├─ imports.py / enrich.py            ← find_import_edges / enrich_rows
│
├─ app/                                    # ports+model+helpers+cypher; NEVER adapters
│  ├─ pipeline/
│  │  ├─ build.py                          ← pipeline.py (rebuild/stamp_revision; SCIP ports)
│  │  ├─ working_graph.py                  # GraphView implements GraphReader; apply/fork/
│  │  │                                    #   ops_since are internal build mechanics
│  │  ├─ seed.py                           # ScipIndex→Reflex node identities + seed;
│  │  │                                    #   was extract.py + GraphView.seed_scip
│  │  ├─ runner.py                         # sequential: stage sees prior writes;
│  │  │                                    #   parallel: shared input, merge after ALL
│  │  │                                    #   succeed; metadata ownership via meta_keys
│  │  ├─ checks.py                         ← pilot.verify_pilot
│  │  ├─ indexcheck.py                     ← indexcheck.py
│  │  ├─ sequence.py / parallel.py         # composites; manifest rollup defined below
│  │  └─ stages/                           # purpose-named; GraphReader → StageResult
│  │     ├─ derive_spans.py                ← pilot.stage_spans
│  │     ├─ infer_call_edges.py            ← pilot.stage_calls
│  │     ├─ resolve_imports.py             ← pilot.stage_imports
│  │     ├─ extract_params.py              ← pilot.stage_params
│  │     ├─ enrich_inheritance.py          ← pilot.stage_enrich
│  │     └─ resolve_external_calls.py      ← pilot.stage_external + external.harvest
│  ├─ legacy_cypher/                       # unported stages → LegacyStageDescriptor;
│  │  │                                    #   dialect+caps verified at cli/ wiring;
│  │  │                                    #   retires with cypher_compat
│  │  ├─ nodes.py / external_scip.py / stubresolve.py / references.py
│  │  ├─ callshape.py / chunks.py / structure.py / context.py
│  │  ├─ cpg.py / external_norm.py
│  │  ├─ calls.py / imports.py / params.py / enrich.py / spans.py / external.py
│  │  │                                    #   (CLI halves of ported stages — until
│  │  │                                    #   parity+forwarding confirmed)
│  │  └─ quality/                          # checkers that may stamp
│  │     ├─ verify.py / runtime_sig.py / arityaudit.py
│  ├─ evidence/
│  │  ├─ capture.py                        ← evidence.py
│  │  ├─ binding.py                        # bind policy: matched/ambiguous/unresolved
│  │  │                                    #   → materialized facts       ← analyzers.py
│  │  └─ trace.py                          ← trace.py (via ports/runtime)
│  ├─ annotations/
│  │  ├─ annotate.py / audit.py            ← as named (via ports/llm)
│  ├─ exploration/
│  │  └─ symbols.py                        # lookup/disambiguation        ← inspect.py
│  │                                       #   (`inspect` = the CLI command name)
│  ├─ retrieval/
│  │  └─ retrieval.py                      # index/query; attach semantic_vector to snapshots
│  └─ evaluation/                          # all via ports/evaluation/workspace.py;
│  │  ├─ workspace.py / workspace_write.py #   Relate+OCG impls injected — no direct
│  │  ├─ comparison.py / memory_probe.py   #   engine instantiation
│  │  └─ gate.py
│
├─ cli/                                    # argv + composition root; injects adapters
│  ├─ main.py                              # wires Relate, SCIP ports, Pyrefly and providers;
│  │                                       #   verifies stage dialect+capabilities
│  ├─ build.py / capture.py / retrieve.py / inspect.py / evaluate.py
│  └─ memory_probe_child.py                # child composition root; selects workspace factory
│
└─ resources/
   └─ schema.md

Dependency rules:
  model/    → model only
  ports/    → model and their own port package. The only allowed cross-port
              import is ports/legacy/stage.py → ports/cypher.
  cypher/   → model + ports (emits text, executes nothing)
  adapters/ → ports + model + cypher; only layer importing provider libs
  helpers/  → model + ports
  app/      → ports + model + helpers + cypher
  cli/      → everything. Outside adapters/ itself, only CLI composition roots
              may import adapters/. Tests use the same wiring or test-owned fakes.
  tests live under bench/tests/, with canned drivers and fixtures in tests/support/.

Migration (parity-gated):
  GATE: capture replay parity against the current build BEFORE slice 0.
        Include pinned SCIP and LSP replay, non-ASCII source columns, and
        project-root rebinding to a different checkout path. Record revision,
        graph and query outputs. Rerun the same checks after every slice.
  0. ScipIndex and injected SCIP ingestion ports. Migrate every protobuf
     consumer, including positions.py and comparison.py. Replay pinned inputs
     with project-root rebinding against a different checkout path and test
     non-ASCII source columns.

  1. Cypher driver cutover. See the slice 1 plan below.
  2. Working graph, stage results, and snapshot publication. See the slice 2
     plan below.
  3. Published-snapshot exploration. See the slice 3 plan below.
  4. Snapshot-backed evidence and retrieval. See the slice 4 plan below.
  5. Port the call-shape stage out of the legacy Cypher rebuild. See the slice 5
     plan below.
  6. Port cAST chunking and rechunk reconciliation. See the slice 6 plan below.
  7. Port structural graph derivation. See the slice 7 plan below.
  8. Port function signatures and chunk context. See the slice 8 plan below.
  9. Port CPG containment and return-annotation edges. See the slice 9 plan below.
  10. Port graph verification and remove the suffix scratch phase. See the slice 10 plan below.
  11. Port SCIP external calls and stub enrichment. See the slice 11 plan below.
  12. Port non-call references and remove the final rebuild scratch phase. See the slice 12 plan below.
  13. Preserve exact snapshot endpoint identities.
  14. Restore CLI composition and error handling.
  15. Repair stage reconciliation and input declarations.
  16. Harden evidence ingestion and runtime capture.
  17. Harden retrieval and symbol lookup.
  18. Finish dependency boundaries and resolve typing diagnostics.
  19. Stabilize graph reads and measure execution costs.
  20. Enforce a Cypher-representable Op and property contract.
  21. Add an incremental Op-batch Cypher compiler.
  22. Verify Python-vs-Cypher parity with a differential Op harness.
  23. Retire Aura Data API, GraphRAG, and GDS leftovers.
  24. Retire the pilot.py compatibility façade.
  25. Consolidate duplicate runtime subprocess modules.
  26. Relocate pure _*.py stage helpers under helpers/.
  27. Retire relate_session.py, ports/legacy/, and adapters/legacy/.
```

## Dependencies

The following tree is a snapshot of bench/ taken at precisely:
12/23/2026 08:04 PM, or 2026-12-23T20:04:00Z.

Reflex import map extracted from `codemap --deps .` with `bench/` as the working directory.

```text
  _external_scip ───▶ cerberus_bench/reflex/calls, cerberus_bench/reflex/indexcheck, cerberus_bench/reflex/positions
  _references ──┬──▶ cerberus_bench/reflex/_external_scip
                ├──▶ cerberus_bench/reflex/_stubresolve
                ├──▶ cerberus_bench/reflex/calls
                ├──▶ cerberus_bench/reflex/indexcheck
                ├──▶ cerberus_bench/reflex/nodes
                └──▶ cerberus_bench/reflex/positions
  _runtime_worker ───▶ cerberus_bench/reflex/runtime_probe
  _stubresolve ───▶ cerberus_bench/reflex/paths
  _tracer ───▶ cerberus_bench/reflex/paths
  _verify ───▶ cerberus_bench/reflex/paths
  cypher_compat ───▶ cerberus_bench/reflex/ports/cypher/driver, cerberus_bench/reflex/ports/cypher/result, cerberus_bench/reflex/ports/cypher/tx, cerberus_bench/reflex/ports/legacy/session
  driver ──┬──▶ cerberus_bench/reflex/ports/cypher/capabilities
           ├──▶ cerberus_bench/reflex/ports/cypher/driver
           ├──▶ cerberus_bench/reflex/ports/cypher/result
           ├──▶ cerberus_bench/reflex/ports/cypher/tx
           ├──▶ cerberus_bench/reflex/adapters/relate/result
           └──▶ cerberus_bench/reflex/adapters/relate/tx
  record ───▶ cerberus_bench/reflex/ports/cypher/record
  result ───▶ cerberus_bench/reflex/ports/cypher/record, cerberus_bench/reflex/ports/cypher/result, cerberus_bench/reflex/adapters/relate/record
  snapshot ───▶ cerberus_bench/reflex/_neo4j, cerberus_bench/reflex/model/graph/records, cerberus_bench/reflex/model/graph/revision, cerberus_bench/reflex/model/graph/snapshot
  store ──┬──▶ cerberus_bench/reflex/model/graph/records
          ├──▶ cerberus_bench/reflex/model/graph/revision
          ├──▶ cerberus_bench/reflex/model/graph/snapshot
          ├──▶ cerberus_bench/reflex/model/graph/traversal
          ├──▶ cerberus_bench/reflex/ports/graph/reader
          ├──▶ cerberus_bench/reflex/ports/graph/store
          └──▶ cerberus_bench/reflex/adapters/relate/snapshot
  tx ───▶ cerberus_bench/reflex/ports/cypher/result, cerberus_bench/reflex/ports/cypher/tx, cerberus_bench/reflex/adapters/relate/result
  embedder ───▶ cerberus_bench/providers/live_transports
  reranker ───▶ cerberus_bench/providers/live_transports
  probe ───▶ cerberus_bench/reflex/ports/runtime/probe, cerberus_bench/reflex/runtime_probe, cerberus_bench/reflex/adapters/runtime/tracer, cerberus_bench/reflex/adapters/runtime/worker
  decode ───▶ cerberus_bench/reflex/model/scip/index, cerberus_bench/reflex/ports/scip/ingestion, cerberus_bench/reflex/adapters/scip/pb2/scip_pb2
  pyrefly_index ───▶ cerberus_bench/reflex/model/scip/index, cerberus_bench/reflex/ports/scip/ingestion, cerberus_bench/reflex/adapters/scip/decode
  analyzers ──┬──▶ cerberus_bench/reflex/app/evidence/__init__
              ├──▶ cerberus_bench/reflex/app/pipeline/working_graph
              ├──▶ cerberus_bench/reflex/model/graph/changes
              ├──▶ cerberus_bench/reflex/model/graph/records
              └──▶ cerberus_bench/reflex/ports/graph/store
  annotate ───▶ cerberus_bench/reflex/paths
  binding ──┬──▶ cerberus_bench/reflex/model/graph/changes
            ├──▶ cerberus_bench/reflex/model/graph/records
            ├──▶ cerberus_bench/reflex/ports/graph/reader
            ├──▶ cerberus_bench/reflex/ports/graph/store
            └──▶ cerberus_bench/reflex/app/pipeline/working_graph
  capture ──┬──▶ cerberus_bench/reflex/app/pipeline/working_graph
            ├──▶ cerberus_bench/reflex/ports/graph/reader
            ├──▶ cerberus_bench/reflex/ports/runtime/probe
            ├──▶ cerberus_bench/reflex/app/evidence/binding
            ├──▶ cerberus_bench/reflex/app/evidence/proposals
            ├──▶ cerberus_bench/reflex/app/evidence/signatures
            └──▶ cerberus_bench/reflex/app/evidence/trace
  proposals ──┬──▶ cerberus_bench/reflex/model/graph/changes
              ├──▶ cerberus_bench/reflex/model/graph/records
              ├──▶ cerberus_bench/reflex/ports/graph/reader
              ├──▶ cerberus_bench/reflex/app/evidence/binding
              └──▶ cerberus_bench/reflex/app/evidence/validate
  signatures ───▶ cerberus_bench/reflex/model/graph/changes, cerberus_bench/reflex/ports/graph/reader, cerberus_bench/reflex/app/evidence/binding, cerberus_bench/reflex/app/evidence/validate
  trace ──┬──▶ cerberus_bench/reflex/model/graph/changes
          ├──▶ cerberus_bench/reflex/model/graph/records
          ├──▶ cerberus_bench/reflex/ports/graph/reader
          ├──▶ cerberus_bench/reflex/app/evidence/binding
          └──▶ cerberus_bench/reflex/app/evidence/validate
  symbols ───▶ cerberus_bench/reflex/model/graph/records, cerberus_bench/reflex/ports/graph/reader
  traversal ───▶ cerberus_bench/reflex/model/graph/records, cerberus_bench/reflex/ports/graph/reader
  runner ───▶ cerberus_bench/reflex/app/pipeline/working_graph, cerberus_bench/reflex/model/graph/changes, cerberus_bench/reflex/model/pipeline/stage, cerberus_bench/reflex/ports/pipeline/stage
  seed ───▶ cerberus_bench/reflex/model/graph/records, cerberus_bench/reflex/model/scip/index, cerberus_bench/reflex/nodes, cerberus_bench/reflex/app/pipeline/working_graph
  _support ───▶ cerberus_bench/reflex/model/graph/changes, cerberus_bench/reflex/model/graph/records, cerberus_bench/reflex/ports/graph/reader
  derive_call_shapes ──┬──▶ cerberus_bench/reflex/callshape
                       ├──▶ cerberus_bench/reflex/model/graph/changes
                       ├──▶ cerberus_bench/reflex/model/graph/records
                       ├──▶ cerberus_bench/reflex/model/pipeline/stage
                       ├──▶ cerberus_bench/reflex/ports/graph/reader
                       └──▶ cerberus_bench/reflex/ports/pipeline/stage
  derive_chunks ──┬──▶ cerberus_bench/chunking
                  ├──▶ cerberus_bench/models
                  ├──▶ cerberus_bench/reflex/_sources
                  ├──▶ cerberus_bench/reflex/chunks
                  ├──▶ cerberus_bench/reflex/model/graph/changes
                  ├──▶ cerberus_bench/reflex/model/graph/records
                  ├──▶ cerberus_bench/reflex/model/pipeline/stage
                  ├──▶ cerberus_bench/reflex/ports/graph/reader
                  └──▶ cerberus_bench/reflex/ports/pipeline/stage
  derive_context ──┬──▶ cerberus_bench/reflex/_sources
                   ├──▶ cerberus_bench/reflex/model/graph/changes
                   ├──▶ cerberus_bench/reflex/model/graph/records
                   ├──▶ cerberus_bench/reflex/model/pipeline/stage
                   ├──▶ cerberus_bench/reflex/ports/graph/reader
                   └──▶ cerberus_bench/reflex/ports/pipeline/stage
  derive_cpg ──┬──▶ cerberus_bench/reflex/_cpg
               ├──▶ cerberus_bench/reflex/_sources
               ├──▶ cerberus_bench/reflex/model/graph/changes
               ├──▶ cerberus_bench/reflex/model/graph/records
               ├──▶ cerberus_bench/reflex/model/pipeline/stage
               ├──▶ cerberus_bench/reflex/ports/graph/reader
               └──▶ cerberus_bench/reflex/ports/pipeline/stage
  derive_external_scip ──┬──▶ cerberus_bench/reflex/app/pipeline/stages/_support
                         ├──▶ cerberus_bench/reflex/_external_scip
                         ├──▶ cerberus_bench/reflex/indexcheck
                         ├──▶ cerberus_bench/reflex/model/graph/changes
                         ├──▶ cerberus_bench/reflex/model/graph/records
                         ├──▶ cerberus_bench/reflex/model/pipeline/stage
                         ├──▶ cerberus_bench/reflex/ports/graph/reader
                         └──▶ cerberus_bench/reflex/ports/pipeline/stage
  derive_references ──┬──▶ cerberus_bench/reflex/app/pipeline/stages/_support
                      ├──▶ cerberus_bench/reflex/_references
                      ├──▶ cerberus_bench/reflex/indexcheck
                      ├──▶ cerberus_bench/reflex/model/graph/changes
                      ├──▶ cerberus_bench/reflex/model/graph/records
                      ├──▶ cerberus_bench/reflex/model/pipeline/stage
                      ├──▶ cerberus_bench/reflex/ports/graph/reader
                      └──▶ cerberus_bench/reflex/ports/pipeline/stage
  derive_spans ──┬──▶ cerberus_bench/reflex/model/graph/changes
                 ├──▶ cerberus_bench/reflex/model/graph/records
                 ├──▶ cerberus_bench/reflex/model/pipeline/stage
                 ├──▶ cerberus_bench/reflex/ports/graph/reader
                 ├──▶ cerberus_bench/reflex/ports/pipeline/stage
                 └──▶ cerberus_bench/reflex/spans
  derive_structure ──┬──▶ cerberus_bench/reflex/_sources
                     ├──▶ cerberus_bench/reflex/indexcheck
                     ├──▶ cerberus_bench/reflex/model/graph/changes
                     ├──▶ cerberus_bench/reflex/model/graph/records
                     ├──▶ cerberus_bench/reflex/model/pipeline/stage
                     ├──▶ cerberus_bench/reflex/paths
                     ├──▶ cerberus_bench/reflex/ports/graph/reader
                     ├──▶ cerberus_bench/reflex/ports/pipeline/stage
                     └──▶ cerberus_bench/reflex/structure
  derive_stubresolve ──┬──▶ cerberus_bench/reflex/_stubresolve
                       ├──▶ cerberus_bench/reflex/indexcheck
                       ├──▶ cerberus_bench/reflex/model/graph/changes
                       ├──▶ cerberus_bench/reflex/model/graph/records
                       ├──▶ cerberus_bench/reflex/model/pipeline/stage
                       ├──▶ cerberus_bench/reflex/ports/graph/reader
                       └──▶ cerberus_bench/reflex/ports/pipeline/stage
  derive_verify ──┬──▶ cerberus_bench/reflex/_sources
                  ├──▶ cerberus_bench/reflex/_verify
                  ├──▶ cerberus_bench/reflex/model/graph/changes
                  ├──▶ cerberus_bench/reflex/model/graph/records
                  ├──▶ cerberus_bench/reflex/model/pipeline/stage
                  ├──▶ cerberus_bench/reflex/ports/graph/reader
                  └──▶ cerberus_bench/reflex/ports/pipeline/stage
  enrich_inheritance ──┬──▶ cerberus_bench/reflex/app/pipeline/stages/_support
                       ├──▶ cerberus_bench/reflex/enrich
                       ├──▶ cerberus_bench/reflex/model/graph/changes
                       ├──▶ cerberus_bench/reflex/model/pipeline/stage
                       ├──▶ cerberus_bench/reflex/ports/graph/reader
                       └──▶ cerberus_bench/reflex/ports/pipeline/stage
  extract_params ──┬──▶ cerberus_bench/reflex/app/pipeline/stages/_support
                   ├──▶ cerberus_bench/reflex/model/graph/changes
                   ├──▶ cerberus_bench/reflex/model/pipeline/stage
                   ├──▶ cerberus_bench/reflex/params
                   ├──▶ cerberus_bench/reflex/ports/graph/reader
                   └──▶ cerberus_bench/reflex/ports/pipeline/stage
  infer_call_edges ──┬──▶ cerberus_bench/reflex/app/pipeline/stages/_support
                     ├──▶ cerberus_bench/reflex/calls
                     ├──▶ cerberus_bench/reflex/model/graph/changes
                     ├──▶ cerberus_bench/reflex/model/pipeline/stage
                     ├──▶ cerberus_bench/reflex/ports/graph/reader
                     └──▶ cerberus_bench/reflex/ports/pipeline/stage
  resolve_external_calls ──┬──▶ cerberus_bench/reflex/app/pipeline/stages/_support
                           ├──▶ cerberus_bench/reflex/external
                           ├──▶ cerberus_bench/reflex/model/graph/changes
                           ├──▶ cerberus_bench/reflex/model/graph/records
                           ├──▶ cerberus_bench/reflex/model/pipeline/stage
                           ├──▶ cerberus_bench/reflex/ports/graph/reader
                           └──▶ cerberus_bench/reflex/ports/pipeline/stage
  resolve_imports ──┬──▶ cerberus_bench/reflex/imports
                    ├──▶ cerberus_bench/reflex/model/graph/changes
                    ├──▶ cerberus_bench/reflex/model/graph/records
                    ├──▶ cerberus_bench/reflex/model/pipeline/stage
                    ├──▶ cerberus_bench/reflex/ports/graph/reader
                    └──▶ cerberus_bench/reflex/ports/pipeline/stage
  working_graph ──┬──▶ cerberus_bench/reflex/model/graph/changes
                  ├──▶ cerberus_bench/reflex/model/graph/records
                  ├──▶ cerberus_bench/reflex/model/graph/revision
                  ├──▶ cerberus_bench/reflex/model/graph/traversal
                  └──▶ cerberus_bench/reflex/ports/graph/reader
  audit ───▶ cerberus_bench/reflex/paths
  build ───▶ cerberus_bench/reflex/cli/build, cerberus_bench/reflex/paths, cerberus_bench/reflex/scipgen
  calls ──┬──▶ cerberus_bench/reflex/_neo4j
          ├──▶ cerberus_bench/reflex/_sources
          ├──▶ cerberus_bench/reflex/adapters/scip/decode
          ├──▶ cerberus_bench/reflex/indexcheck
          ├──▶ cerberus_bench/reflex/nodes
          ├──▶ cerberus_bench/reflex/paths
          ├──▶ cerberus_bench/reflex/positions
          └──▶ cerberus_bench/reflex/relate_session
  callshape ───▶ cerberus_bench/reflex/_neo4j, cerberus_bench/reflex/_sources, cerberus_bench/reflex/paths, cerberus_bench/reflex/positions
  chunks ──┬──▶ cerberus_bench/chunking
           ├──▶ cerberus_bench/models
           ├──▶ cerberus_bench/reflex/_neo4j
           ├──▶ cerberus_bench/reflex/_sources
           └──▶ cerberus_bench/reflex/paths
  _common ───▶ cerberus_bench/reflex/ports/graph/reader, cerberus_bench/reflex/ports/graph/store
  inspect ──┬──▶ cerberus_bench/reflex/adapters/relate/store
            ├──▶ cerberus_bench/reflex/app/exploration/symbols
            ├──▶ cerberus_bench/reflex/app/exploration/traversal
            ├──▶ cerberus_bench/reflex/model/graph/records
            ├──▶ cerberus_bench/reflex/ports/graph/reader
            ├──▶ cerberus_bench/reflex/ports/graph/store
            └──▶ cerberus_bench/reflex/cli/_common
  retrieve ──┬──▶ cerberus_bench/reflex/adapters/relate/store
             ├──▶ cerberus_bench/reflex/adapters/retrieval/__init__
             ├──▶ cerberus_bench/reflex/app/evidence/__init__
             ├──▶ cerberus_bench/reflex/app/retrieval/retrieval
             ├──▶ cerberus_bench/reflex/model/graph/snapshot
             ├──▶ cerberus_bench/reflex/ports/graph/store
             └──▶ cerberus_bench/reflex/cli/_common
  comparison ──┬──▶ cerberus_bench/reflex/app/pipeline/working_graph
               ├──▶ cerberus_bench/reflex/lsp_script
               ├──▶ cerberus_bench/reflex/model/graph/canonical
               ├──▶ cerberus_bench/reflex/model/graph/snapshot
               ├──▶ cerberus_bench/reflex/model/scip/index
               ├──▶ cerberus_bench/reflex/pipeline
               ├──▶ cerberus_bench/reflex/ports/graph/store
               ├──▶ cerberus_bench/reflex/ports/scip/ingestion
               └──▶ cerberus_bench/reflex/publish
  context ───▶ cerberus_bench/reflex/_sources, cerberus_bench/reflex/paths
  cpg ───▶ cerberus_bench/reflex/_cpg, cerberus_bench/reflex/_sources, cerberus_bench/reflex/paths
  datapi ───▶ cerberus_bench/reflex/_neo4j
  enrich ──┬──▶ cerberus_bench/reflex/adapters/scip/decode
           ├──▶ cerberus_bench/reflex/calls
           ├──▶ cerberus_bench/reflex/indexcheck
           ├──▶ cerberus_bench/reflex/nodes
           ├──▶ cerberus_bench/reflex/paths
           ├──▶ cerberus_bench/reflex/positions
           └──▶ cerberus_bench/reflex/relate_session
  evidence ───▶ cerberus_bench/reflex/cli/capture
  external ───▶ cerberus_bench/reflex/paths, cerberus_bench/reflex/relate_session
  external_scip ──┬──▶ cerberus_bench/reflex/_external_scip
                  ├──▶ cerberus_bench/reflex/adapters/scip/decode
                  ├──▶ cerberus_bench/reflex/indexcheck
                  ├──▶ cerberus_bench/reflex/model/scip/index
                  └──▶ cerberus_bench/reflex/paths
  gate ──┬──▶ cerberus_bench/reflex/paths
         ├──▶ cerberus_bench/reflex/stats
         ├──▶ cerberus_bench/config
         ├──▶ cerberus_bench/providers/live_transports
         ├──▶ cerberus_bench/queries
         ├──▶ cerberus_bench/runners/decider
         └──▶ cerberus_bench/runners/retrieval
  graphrag ───▶ cerberus_bench/reflex/stats, cerberus_bench/providers/live_transports
  imports ───▶ cerberus_bench/reflex/_neo4j, cerberus_bench/reflex/_sources, cerberus_bench/reflex/paths, cerberus_bench/reflex/relate_session
  lsp_script ───▶ cerberus_bench/reflex/external
  memory_probe ───▶ cerberus_bench/reflex/app/pipeline/working_graph, cerberus_bench/reflex/model/graph/records, cerberus_bench/reflex/workspace
  canonical ───▶ cerberus_bench/reflex/model/graph/records
  changes ───▶ cerberus_bench/reflex/model/graph/records
  revision ───▶ cerberus_bench/reflex/model/graph/records
  stage ───▶ cerberus_bench/reflex/model/graph/changes, cerberus_bench/reflex/model/scip/index
  nodes ───▶ cerberus_bench/reflex/adapters/scip/decode, cerberus_bench/reflex/indexcheck, cerberus_bench/reflex/paths
  params ───▶ cerberus_bench/reflex/_neo4j, cerberus_bench/reflex/_sources, cerberus_bench/reflex/paths, cerberus_bench/reflex/relate_session
  pilot ──┬──▶ cerberus_bench/reflex/adapters/scip/decode
          ├──▶ cerberus_bench/reflex/app/pipeline/runner
          ├──▶ cerberus_bench/reflex/app/pipeline/seed
          ├──▶ cerberus_bench/reflex/app/pipeline/stages/__init__
          ├──▶ cerberus_bench/reflex/app/pipeline/stages/_support
          ├──▶ cerberus_bench/reflex/app/pipeline/working_graph
          ├──▶ cerberus_bench/reflex/external
          ├──▶ cerberus_bench/reflex/indexcheck
          ├──▶ cerberus_bench/reflex/lsp_script
          ├──▶ cerberus_bench/reflex/model/pipeline/stage
          ├──▶ cerberus_bench/reflex/model/scip/index
          ├──▶ cerberus_bench/reflex/paths
          ├──▶ cerberus_bench/reflex/ports/scip/ingestion
          └──▶ cerberus_bench/reflex/publish
  reader ───▶ cerberus_bench/reflex/model/graph/records, cerberus_bench/reflex/model/graph/revision
  ingestion ───▶ cerberus_bench/reflex/model/scip/index
  positions ───▶ cerberus_bench/reflex/model/scip/index
  publish ──┬──▶ cerberus_bench/reflex/adapters/relate/snapshot
            ├──▶ cerberus_bench/reflex/app/pipeline/working_graph
            ├──▶ cerberus_bench/reflex/model/graph/canonical
            ├──▶ cerberus_bench/reflex/model/graph/records
            └──▶ cerberus_bench/reflex/model/graph/snapshot
  references ──┬──▶ cerberus_bench/reflex/_references
               ├──▶ cerberus_bench/reflex/adapters/scip/decode
               ├──▶ cerberus_bench/reflex/indexcheck
               ├──▶ cerberus_bench/reflex/model/scip/index
               └──▶ cerberus_bench/reflex/paths
  relate_session ───▶ cerberus_bench/reflex/adapters/legacy/cypher_compat, cerberus_bench/reflex/adapters/relate/driver
  runtime_sig ───▶ cerberus_bench/reflex/adapters/runtime/worker, cerberus_bench/reflex/paths, cerberus_bench/reflex/runtime_probe
  scipgen ───▶ cerberus_bench/reflex/adapters/scip/decode, cerberus_bench/reflex/adapters/scip/pyrefly_index, cerberus_bench/reflex/model/scip/index, cerberus_bench/reflex/paths
  spans ───▶ cerberus_bench/reflex/_neo4j, cerberus_bench/reflex/_sources, cerberus_bench/reflex/paths, cerberus_bench/reflex/relate_session
  structure ──┬──▶ cerberus_bench/reflex/_sources
              ├──▶ cerberus_bench/reflex/adapters/scip/decode
              ├──▶ cerberus_bench/reflex/indexcheck
              ├──▶ cerberus_bench/reflex/model/scip/index
              ├──▶ cerberus_bench/reflex/paths
              └──▶ cerberus_bench/reflex/positions
  stubresolve ──┬──▶ cerberus_bench/reflex/_stubresolve
                ├──▶ cerberus_bench/reflex/adapters/scip/decode
                ├──▶ cerberus_bench/reflex/indexcheck
                ├──▶ cerberus_bench/reflex/model/scip/index
                └──▶ cerberus_bench/reflex/paths
  treeloom_adapter ───▶ cerberus_bench/reflex/analyzers
  verify ───▶ cerberus_bench/reflex/_neo4j, cerberus_bench/reflex/_sources, cerberus_bench/reflex/_verify
  workspace ──┬──▶ cerberus_bench/reflex/app/pipeline/working_graph
              ├──▶ cerberus_bench/reflex/comparison
              ├──▶ cerberus_bench/reflex/memory_probe
              ├──▶ cerberus_bench/reflex/model/graph/records
              ├──▶ cerberus_bench/reflex/publish
              └──▶ cerberus_bench/reflex/relate_session
  workspace_write ──┬──▶ cerberus_bench/reflex/app/pipeline/working_graph
                    ├──▶ cerberus_bench/reflex/memory_probe
                    ├──▶ cerberus_bench/reflex/publish
                    ├──▶ cerberus_bench/reflex/relate_session
                    └──▶ cerberus_bench/reflex/workspace
```

## Slice 1 — Cypher driver cutover

Route the existing legacy Cypher rebuild through `LegacySession → CypherDriver → Relate`. Preserve the stage order, queries, parameter values, scratch database lifecycle, verification, and publication behavior. The working graph, `GraphStore`, and stage metadata migration belong to slice 2.

1. **Define the ports.** Put `CypherDriver`, `CypherTx`, `CypherResult`, and `CypherRecord` under `ports/cypher/`. Keep execution, transaction control, and result methods abstract. Accept query text and parameters separately. `transact` runs its callback against one transaction, commits on success, rolls back on failure, and propagates the failure. `single()` returns the first row or `None`, and `consume()` drains the result. Specify when results can be read and how iteration interacts with `single()` and `consume()` while preserving the legacy callers' observable behavior. Declare dialect and engine capabilities separately. Keep the Neo4j-shaped driver and session contracts and the typed `LegacyStageDescriptor` under `ports/legacy/`.
2. **Implement the Relate driver and invert the shim.** Put the native connection, transaction, record, and result handling under `adapters/relate/`. Make `adapters/legacy/cypher_compat.py` implement the legacy API over the new port. Forward `run()` parameters unchanged. Route `execute_write()` through `transact()` and pass a transaction-backed session to the callback so every query in it uses the same transaction. Establish one owner for closing the scratch connection and exercise cleanup on stage failure. Keep the current compatibility path available to callers outside this cutover until they migrate.
3. **Wire and cut over the rebuild path.** In CLI composition, check each legacy stage descriptor against the selected driver's dialect and required capabilities before stage execution. Inject the scratch-driver factory and legacy bridge into rebuild, and pass the same dependencies through comparison and other repository-owned rebuild callers. Use one fresh scratch connection per rebuild for graph loading, legacy stages, and readback. Keep the root `build.py`, `evidence.py`, and `retrieval.py` command behavior intact. Move affected calls and tests in the same change. The only cross-port import remains `ports/legacy/stage.py → ports/cypher`.

### Exit gate

- Run driver and shim conformance tests against Relate. Cover parameter forwarding, empty and multi-row `single()`, iteration and draining, result lifetime, successful commit, rollback after a callback fails, and connection cleanup. Verify that incompatible dialects or missing capabilities fail before a legacy stage starts.
- Run the scoped Reflex suites and replay the pinned SCIP and LSP inputs, including non-ASCII columns and checkout-root rebinding. Require the complete portable graph, including `ReflexRevision`, to match `base-graph.normalized.json`. Compare Relate and OCG query rows and capability statuses against `workspace-queries.normalized.json`, including the edge-lookup probe. Keep both slice 0 fixtures fixed during the cutover.
- Check the documented module commands and verify that a failed legacy stage leaves the published target untouched. Record the tests and any parity differences before starting slice 2.

## Slice 2 — Working graph and snapshot store

Move the build onto application-owned graph state, typed stage results, and an injected `GraphStore`. Deliver **build → verify → publish → reopen** through the existing build command. Keep the slice 1 Cypher phase on its injected scratch driver and legacy bridge. Symbol lookup and the end-to-end exploration workflow belong to slice 3.

1. **Move graph state and define the graph ports.** Put graph records, changes, revision, and materialized snapshot types in `model/graph/`. Move `GraphView` into `app/pipeline/working_graph.py` and move SCIP-to-node seeding into `app/pipeline/seed.py`. Keep `apply`, `fork`, and `ops_since` internal to the working graph and runner where still needed. Stages obtain one stable `GraphReader` per invocation. `GraphSnapshot` holds materialized records and the base revision. Keep the portable canonical form and revision hash established in slice 0. Move canonicalization away from provider-specific publication code so both build and comparison can use it. Migrate repository imports and tests with the move. If `paths.py` moves in this slice, test `REPO`, `BENCH`, and `PACKAGE` against the actual checkout, bench project, and Reflex package roots.
2. **Introduce typed stage results and migrate the pilot runner.** Add `StageContext`, `StageManifest`, `WriteClaim`, and `StageResult` with the owners defined below. Convert the six graph-native stages to return changes and metadata. Inject the LSP factory into the external-call stage. The sequential runner applies each validated result before starting the next stage. The parallel runner gives every member the same input reader, checks declared requirements and ownership, and applies results in declared order after every member succeeds and every result validates. Keep graph changes and metadata private to the candidate build until the batch succeeds. Implement and test metadata ownership, conflict detection, and nested manifest rollup before adding any executable `Sequence` or `Parallel` composites. Existing sequential and parallel entry points are sufficient for the cutover.
3. **Implement the Relate snapshot store.** Define `GraphReader` and `GraphStore` in `ports/graph/`. Implement `publish(GraphSnapshot, SnapshotTarget) → SnapshotRef` and `open(SnapshotRef) → GraphReader` in `adapters/relate/`. Reject an unstamped snapshot before writing. Reuse the existing Relate materialization and write logic, including the temporary `.rl` file, native handle close, and atomic replacement. Return a reference only after publication succeeds. The reference identifies the artifact independently of its base revision. `open` must read the artifact identified by that reference or reject it if the destination was replaced and the artifact is unavailable. Derive the opened reader from the same artifact whose identity was validated. Keep scratch graph loading and readback separate from publishing verified snapshots.
4. **Cut over publication and preserve callers.** CLI composition injects the store and turns the existing `.rl` path argument into a `SnapshotTarget`. The build verifies the working graph, stamps its base revision, materializes the snapshot, and publishes it through the port. Route comparison's optional publication through the same injected store and retain its separate publication timing. Enforce the base-revision precondition in evidence binding. Keep documented `build`, `evidence`, and `retrieval` argument and exit behavior. Where evidence, retrieval, or evaluation still uses path-based entry points, keep compatibility paths working while migrating their callers with each moved module.

### Exit gate

- Test stable stage input, sequential visibility, shared parallel input, declared-order merge, undeclared metadata, duplicate ownership, nested manifest rollup, and a failed parallel stage leaving the input graph and metadata untouched.
- Test build publication and reopen through `GraphStore`. Check that unstamped publication and evidence binding fail, that published readers expose a base revision, and that a stale reference cannot silently open a replacement. Exercise publication failure with an existing target and verify that it remains readable with the same content. Run the documented module commands and the moving-path regression if applicable.
- Rerun the slice 0 replay gate with its fixtures fixed. Compare the complete portable graph and revision, run non-ASCII column and root-rebinding cases, and match the saved Relate and OCG query rows and capability statuses. Rerun the slice 1 driver conformance tests and record the results before starting slice 3.

## Slice 3 — Published-snapshot exploration

Deliver **build → verify → publish → open → find a symbol → traverse typed relationships** with pinned SCIP and LSP inputs. Keep lookup and traversal usable as application functions over `GraphReader`. The local inspection path requires a published `.rl` artifact. GraphQL, source-position lookup, and higher-level queries such as blast radius remain deferred.

1. **Open a published artifact.** Wire `GraphStore` in `cli/inspect.py`. For a path supplied at the CLI, use a Relate adapter operation to obtain a `SnapshotRef` for the existing artifact, then call `GraphStore.open(ref)`. Keep filesystem paths and artifact identity checks in composition and the adapter. Reuse the same opened reader for the entire inspection. Report missing, unstamped, and stale artifacts using the store's error contract. If the artifact changes between obtaining the reference and opening it, surface the stale-reference error.
2. **Resolve symbols by graph identity.** Implement lookup in `app/exploration/symbols.py`. Search name, path, and qualified name, with label filtering and an explicit external search mode for `ExternalFunction` and `ExternalClass`. Return typed candidates carrying their `NodeKey`, display name, labels, and source location where available. Order candidates deterministically and retain the distinction between missing, unique, and ambiguous matches. Ambiguous results list candidates for the caller to narrow. Use the selected `NodeKey` for subsequent reads so duplicate display names or source locations cannot redirect traversal.
3. **Traverse through `GraphReader`.** Use the existing `outgoing`, `incoming`, and `subgraph` operations for direction, relationship-type filtering, and bounded hop counts. Return graph keys, relationship types, and properties from the selected snapshot. Preserve distinct edges even when their endpoints or display names agree. Use stable output ordering and count distinct reached nodes in label summaries. Keep formatting and exit codes in the CLI.
4. **Cut over the inspection command.** Add `cli/inspect.py` and forward `python -m cerberus_bench.reflex.inspect` to it. Document `python -m cerberus_bench.reflex.inspect --base base.rl TERM` and retain `--label`, `--external`, and `--depth`. Expose direction and relationship-type filtering through the same command. The new inspection command reads the local snapshot through `GraphStore`. Keep the documented `build`, `evidence`, and `retrieval` forwarding behavior and update repository-owned callers and tests with any moves.

### Exit gate

- Test internal and external matches, label filters, missing and ambiguous results, and duplicate names with distinct `NodeKey` values. Assert stable candidate ordering and that traversal starts from the selected key.
- Test incoming and outgoing relationships, type filtering, depth limits, cycles, and distinct edges with the same displayed endpoints. Verify that summaries and printed results come from the opened snapshot and remain deterministic.
- Run build and inspect against the pinned replay workload. Assert a known symbol and its expected typed relationships from the published artifact without Neo4j configuration or model providers. Exercise a stale or unavailable artifact, and verify that an unsuccessful inspection leaves the artifact untouched.
- Rerun the fixed slice 0 graph, revision, and Relate/OCG query baselines, including non-ASCII columns and checkout-root rebinding. Rerun the slice 1 driver and slice 2 snapshot regressions and smoke-test the documented module entry points.

## Slice 4 — Snapshot-backed evidence and retrieval

Move `evidence capture/apply` and `retrieval index/query` onto the snapshot store used by build and inspection. Deliver **publish base → capture or replay evidence → publish enriched snapshot → index → query**. The base revision remains the evidence lineage across derived artifacts. Each published artifact gets its own `SnapshotRef`. The base build and structural inspection still work without runtime capture or semantic providers.

1. **Record the compatibility baseline.** Before moving the command bodies, capture evidence output and semantic query results from a stamped fixture using a saved workload artifact and deterministic embedder and reranker doubles. Include the CLI exit behavior, unresolved diagnostics, graph properties, ranked results, and timing field names. Compare the presence and meaning of timing fields without pinning elapsed values. Keep the slice 0 graph, revision, and workspace-query parity fixtures fixed.
2. **Move evidence workflows behind application interfaces.** Put capture and apply orchestration under `app/evidence/`. CLI composition resolves `--base` to a `SnapshotRef`, opens it through `GraphStore`, and injects the reader, publication target, and runtime capture port as needed. Keep trace capture and signature probing behind the runtime adapter. Preserve source fingerprint checks before and after capture, existing artifact envelopes, and workload exit status. Bind trace, signatures, and saved proposals only to a stamped matching base revision. Preserve unresolved and ambiguous results, abstention, idempotent replay, and the arity audit required when applying signatures. If that audit still needs Cypher, inject its scratch execution path through the existing driver and bridge. Apply accepted changes to an application-owned working copy, then publish the resulting snapshot through `GraphStore`. Preserve the evidence command's separate-target rule.
3. **Move retrieval into application code and provider wiring into the CLI.** Put the existing embedder and reranker contracts in `ports/retrieval/`, and wrap live transports in `adapters/retrieval/`. Keep indexing and search in `app/retrieval/retrieval.py`. Index through graph changes and publish through `GraphStore`, preserving `semantic_vector` storage and the provider, model, and dimension metadata. Keep contextual document grouping and the association between each vector and its chunk key. Search the opened reader with the existing cosine scoring and deterministic tie order. Apply optional reranking to the same bounded set of candidates. Query execution uses the provider and model recorded on the snapshot and does not publish. Keep the current CLI argument, output, and exit behavior.
4. **Cut over the entry points and their callers.** Wire `cli/capture.py` for both evidence subcommands and `cli/retrieve.py` for indexing and querying. Keep the root `evidence.py` and `retrieval.py` module commands as thin forwarders. Move repository-owned imports and corresponding tests in the same change. Keep adapter construction in CLI composition; application use cases receive ports or factories. Live annotation and audit migration, retirement of legacy Cypher stages, and evaluation workspace changes remain outside this slice.

## Exit gate

- Run the end-to-end path with pinned inputs and deterministic providers. Reopen the enriched and indexed artifacts and verify their retained base revision, changed graph content, and artifact references. Compare evidence diagnostics and semantic results against the recorded compatibility baseline.
- Verify mismatched or unstamped revisions are rejected before binding. Exercise source changes during capture, partial or unresolved observations, proposal abstention, repeated artifact application, signature auditing, and the separate-target rule. Verify capture does not mutate the base snapshot and failed application leaves an existing target unchanged.
- Test provider/model and dimension mismatches, invalid embedding batch shape, contextual chunk-to-vector alignment, stable score ties, and optional reranking. Verify failed indexing leaves an existing target unchanged and querying does not rewrite the opened artifact.
- Run the documented module commands. Rerun slices 0–3 exit-gate suites, including fixed full graph/revision replay and Relate/OCG query parity. Record the focused results and any intentional behavior changes.

## Slice 5 — Port the call-shape stage

Move call-shape derivation into a graph-native stage in `app/pipeline/stages/derive_call_shapes.py`. It runs after `references` and before `chunks`, where the Cypher writer runs today. It reads source and existing call relationships and returns `StageResult` changes for `arg_count`, `kw_count`, `kw_names`, `star_args`, and `receiver_kind`. The other Cypher stages stay on the slice 1 driver and bridge.

1. **Capture parity at the stage boundary.** Reuse the pre-callshape fixture in `tests/test_reflex_workspace_write.py` and the existing `CALLSHAPE_UPDATE` as the independent reference. Feed both implementations the same graph and source inputs. Compare canonical nodes, the relationship multiset and its properties, and the number of matched relationships. Ignore storage-generated identities in the comparison and preserve edge multiplicity. Keep the existing Relate/OCG write evaluation separate from this old-versus-new stage comparison.
2. **Port the matching and property updates.** Reuse `receiver_kind`, `call_shapes`, and `shape_rows` from provider-free source extraction. Preserve the existing caller path and definition-line match, callee token coordinates, receiver classifications, and argument-count conventions. Match existing `CALLS` and `CALLS_EXTERNAL` edges by caller and non-null call-site coordinates. Stamp every matching `EdgeKey` and preserve previously stored properties outside the five shape fields. Declare the call relationship inputs and property write claims in the manifest. Emit changes through the existing operation types and apply them through the runner. Keep joins over graph identities in the application stage and leave position normalization changes for a separate slice.
3. **Cut over at the same point in rebuild.** Run the legacy prefix through `references`, read back its graph, and run the new stage on that working view. Seed a fresh private scratch database with the updated graph and run the legacy suffix starting at `chunks`. Close each scratch connection on success or failure. Check capabilities for the legacy stages that remain, remove the `callshape` entry from the default legacy runner, and preserve the `callshape` timing key while measuring the extra readback and reseed separately. Update the slice 1 single-driver regression to assert one driver per scratch phase and cleanup for both phases. Use the existing load/readback path for this cutover and defer a general incremental Cypher compiler.
4. **Preserve the existing command and evaluation baseline.** Keep the supported `callshape` Python exports and standalone command, including `CALLSHAPE_UPDATE` and `shape_rows`, while the workspace write benchmark still consumes them. If extraction moves, re-export its supported names from the compatibility module and verify the public export tests. Production rebuild uses the graph-native stage. The legacy query remains available for the evaluation harness and stage parity test.

### Exit gate

- Compare the graph immediately after both stage implementations. Include internal and external calls, multiple matching caller or relationship identities, parallel edges, missing and null coordinates, nested callers, non-ASCII source columns, keyword arguments, unpacking, and preservation of unrelated properties.
- Verify that `chunks` and the remaining suffix see the stamped graph. Exercise failures in the legacy prefix, graph-native stage, and legacy suffix. Confirm scratch resources close and an existing published target remains unchanged.
- Rerun the fixed slice 0 replay fixtures, comparing the full portable graph and revision and the saved Relate/OCG query rows and capability statuses. Rerun the driver, snapshot, exploration, evidence, retrieval, and public export tests. Record the stage comparison and the cost of the scratch handoff before selecting the next Cypher stage to port.

## Slice 6 — Port cAST chunking and rechunk reconciliation

Move the `chunks` rebuild stage into `app/pipeline/stages/derive_chunks.py`. Run it immediately after `DeriveCallShapes` in the same graph-native phase. Keep the legacy prefix through `references` and start the legacy suffix at `structure`. `structure`, `context`, `cpg`, and `verify` continue to use the existing scratch Cypher path. This cutover keeps the two scratch phases introduced in Slice 5.

### Implementation plan

1. **Capture stage-boundary parity.** Start both the legacy `chunks` writer and the graph-native stage from the same post-callshape graph and source tree. Capture separate reference results for a fresh build and a rechunk. The rechunk fixture should have a source file whose chunk count shrinks, a retained chunk whose overlapping function span changes, and an unrelated file or root. Compare canonical node and relationship multisets, including properties and edge counts. Keep the old writer as the independent reference during the cutover.
2. **Add keyed detach deletion.** Add a model operation such as `DeleteNode(key)` and implement it in the working graph. Deleting a node removes its incoming and outgoing edges, including self-loops and parallel edges. A missing key is a no-op. Later operations in the same batch see the deletion, and the input view remains intact. Keep chunk reconciliation sequential. Its write claims must cover chunk nodes and direct link writes, and a batch that can overlap with the delete's incident-edge writes must be rejected until those writes can be represented and checked. No Cypher compiler support is needed because deletion runs against the working graph before reseeding.
3. **Derive chunks and reconcile the working graph.** Reuse the bench's `CastChunker`, current source discovery and reading, and the `--budget` setting. Preserve `Chunk` keys by `(path, chunk_index)`, text and variant, inclusive spans, and relative paths. Create chunks for matching `File` nodes and preserve `File → CONTAINS → Chunk`. Delete obsolete chunk keys only for successfully rechunked files under the selected root, and preserve a source-read failure as a stage failure. Rebuild `CHUNK_OF` using same-file span overlap and inclusive `overlap_lines`. Preserve the legacy scoping distinction: old link deletion is root-scoped, while the link and coverage passes consider the graph's existing chunks. Reuse `union_lines` and `score_coverage` so nested spans count each covered line once. Preserve `function_lines`, `purity`, and `budget_unit`. Return ordered graph changes and owned chunk metadata through `StageResult`.
4. **Cut over and keep compatibility.** Pass the rebuild budget into the new stage and declare its file and function-span inputs. Register the stage as a boundary stage after `callshape`. Remove `chunks` from the default legacy suffix and its capability descriptor. Reseed the existing suffix scratch phase once with the graph containing both stages' changes. Preserve the `chunks` timing key and report the handoff timings separately from derivation. Keep the standalone `python -m cerberus_bench.reflex.chunks` command and its supported `score_coverage` and `union_lines` imports. If source extraction or scoring moves, update repository-owned imports and compatibility exports together.

### Acceptance criteria

- **Fresh and rechunk parity.** Match the legacy writer's chunk keys, text, variants, spans, file links, `CHUNK_OF` links, overlap counts, and coverage properties. Cover zero-chunk output, shorter rechunks, changed spans, nested definitions, files missing from the graph, and a second root. Verify that stale chunks and incident edges disappear, unaffected chunks remain, and repeating the ported stage adds no duplicate links or chunks.
- **Deletion and failure behavior.** Test detach deletion with incoming, outgoing, self-loop, and parallel edges, and verify that applying the same deletion again is harmless. Exercise a chunking failure before reseeding and verify that an existing published snapshot stays readable and unchanged. Check that the two scratch phases are closed on success and on each failure path that reaches them.
- **Downstream behavior.** Verify that `structure`, `context`, and `verify` receive the rechunked graph. Compare context-enriched chunk text and retrieval results using deterministic providers. Check that removed chunks cannot reappear through context processing or in retrieval results.
- **Migration gate.** Rerun the fixed full graph/revision and Relate/OCG query baselines, including relocated replay and non-ASCII positions. Rerun driver, snapshot, exploration, evidence, retrieval, and export tests. Smoke-test the documented module commands and record chunk-stage timing and scratch handoff costs before advancing.

## Slice 7 — Port structural graph derivation

Move `structure` into the graph-native phase immediately after `chunks`. It is the first stage in the current legacy suffix, so the suffix can start at `context` without adding another scratch handoff. Preserve `context`, `cpg`, and `verify` on the existing Cypher path. This slice changes how structural facts are applied and preserves what the graph says about modules, decorators, exceptions, class membership, overrides, and dispatch.

### Implementation plan

1. **Record stage-boundary parity.** Capture the graph immediately before `structure` on the pinned replay inputs. Run the existing `structure` writer against an isolated Relate copy and record a canonical comparison target. Add focused fixtures for package hierarchy, ambiguous path/line identities, decorators and raises, nested functions, inheritance, and registries. Include a rerun on an already-derived graph and a graph containing another root so the tests distinguish root-scoped reconciliation from graph-wide recomputation.
2. **Port module, decorator, and exception derivation.** Reuse existing AST extraction and the injected `ScipIndex` for symbol binding and source positions. Emit typed changes for `Module` nodes, module `CONTAINS` links, `DECORATED_BY`, and `RAISES`. Preserve graph identities, package and importable flags, missing-target behavior, and the aggregation of repeated sites into `count` and `lines` properties. Match the legacy cleanup scope for each relationship family, including which prior module-to-file links are removed.
3. **Port class relationships and dispatch in dependency order.** Recompute `DECLARES` and `OVERRIDES` from the working graph in the same order as the legacy writer. Preserve innermost enclosing class selection, nested-function exclusions, bounded inheritance traversal, external qualified-name matching, and signature compatibility annotation. Compute `REGISTERED_IN` and `DISPATCHES_TO` after the relationships they consume are available. Reuse existing registry extraction and preserve the legacy merge and update behavior. Compare each relationship family against the legacy output before switching the entire structural stage. Keep intermediate changes inside the structural run until all of its parts succeed.
4. **Cut over and retain compatibility.** Run the structural stage sequentially after `DeriveChunks`, with declared inputs for the SCIP index and required graph facts, owned metadata, and write claims for each affected node or relationship family. Pass the result to the existing suffix and remove `structure` from the default legacy runner and its capability descriptor. Preserve the `structure` timing key and the separate boundary readback and reseed timings. Keep the standalone `structure` command and supported Python exports, including the legacy implementation used for comparison. Migrate internal imports and tests with any moved extraction functions.

### Acceptance criteria

- **Stage parity.** Match the legacy output immediately after structural derivation, comparing canonical nodes, relationships, multiplicity, and properties. Include repeated decorator and raise sites, unresolved symbols, class ownership with nested functions, inheritance depth and diamond paths, external and internal overrides, registry-derived dispatch, and reruns with stale relationships. Confirm that root-scoped cleanup and graph-wide recomputes have the same reach as the current writer.
- **Downstream and failure behavior.** Verify that the existing `context`, `cpg`, and `verify` stages receive the structural facts they expect. A structural failure must leave the input graph and any published target intact, close the prefix scratch driver, and prevent the suffix from starting. Verify two scratch phases on success.
- **Migration gate.** Rerun the fixed full graph/revision and Relate/OCG query baselines with relocated replay and non-ASCII columns. Run the structural registry, runner, driver, snapshot, exploration, evidence, retrieval, and export suites, and smoke-test the documented CLI entry points. Check that Pyrefly resolves first-party imports using the bench package root and record remaining diagnostics separately from runtime or graph parity failures.

## Slice 8 — Port function signatures and chunk context

After Slice 7 moves `structure`, move `context` into the graph-native phase immediately after it. The legacy suffix starts at `cpg` and retains `verify`. Keep the two existing scratch phases. This slice preserves the function signatures consumed by CPG and the chunk context consumed by semantic indexing.

### Implementation plan

1. **Capture the pre-context comparison.** Run the current `context --write` against a private Relate copy of the post-structure graph. Compare that output with the new stage on the same graph and source inputs. Include the default sibling window and explicit zero and wider windows. Capture the exact function properties, chunk properties, contextual text, and reported counts. Keep the standalone writer as the independent reference during the cutover.
2. **Derive function metadata first.** Reuse the AST signature and docstring extraction, including async functions, return annotations, current parse-skip behavior, and the 500-character docstring limit. Match existing `Function` nodes by path and definition line. Preserve the distinction between an absent property and a collected empty docstring. Make the computed signatures visible to the chunk derivation within the same stage result, using an overlay or an internal working view so a failure exposes neither set of updates.
3. **Derive chunk context from graph facts.** Implement a graph-native `context` stage under `app/pipeline/stages/`. Read `CHUNK_OF` for function attribution, class spans for enclosing scope, and `CALLS` and `CALLS_EXTERNAL` for callees. Preserve the legacy ordering, filters, deduplication, signature fallback, and ten-name `uses` limit. Reproduce the before/after window in chunk-index order within each file. Keep the root boundary on chunk writes and preserve the exact values and formatting of `context`, `contextual_text`, `defines`, `uses`, `scope`, `before_names`, and `after_names`. Emit node property changes and declare the inputs, property write claims, and owned metadata in the stage manifest. Keep the original chunk text and links intact.
4. **Cut over rebuild and preserve the command.** Run the new stage after the graph-native `structure` stage and before reseeding the `cpg` and `verify` suffix. Remove `context` from the default legacy runner and its capability descriptor. Keep the `context` timing key and existing boundary timings, and preserve the rebuild sibling default of one. Keep the standalone command and supported imports, including its `--siblings` and `--write` behavior. If helpers move, extract them into provider-free code so the application stage does not import the Neo4j-backed command.

### Acceptance criteria

- **Stage parity.** Compare the full portable graph against the legacy writer on the same input. Cover nested scopes, chunks with and without defining functions, signatures and fallback names, same-name functions in separate files, reordered input rows, filtered and repeated callees, and sibling boundaries. Check byte-for-byte `context` and `contextual_text` and verify that peer-root chunks remain untouched. Reapplying the stage to the same graph and sources must yield the same facts.
- **Downstream parity.** Verify that `cpg` receives the same signature facts and that `verify` accepts the resulting graph. Index the same published fixture with deterministic providers and compare embedding inputs, including grouped inputs, and ranked retrieval results. Preserve chunk identity, source spans, and raw text.
- **Failure and migration gates.** Test a failure during chunk-context derivation after signature extraction. No stage changes should be visible, the suffix should not start, and an existing published target should remain readable and unchanged. Confirm two scratch phases on success. Rerun the fixed graph/revision and Relate/OCG query baselines, relocated replay, and non-ASCII position checks. Run the structural, chunking, retrieval, and public export suites and smoke-test the documented commands. Record the context-stage and boundary timings.

## Slice 9 — Port CPG containment and return-annotation edges

Move `cpg` into the graph-native phase immediately after `context`. Port the two derivations Reflex currently performs: AST definition nesting and `EVAL_TYPE` edges from return annotations. Keep the legacy prefix through `references`, and leave `verify` as the sole stage in the legacy suffix. Rebuild continues to use two scratch phases until verification is ported.

### Implementation plan

1. **Capture the pre-CPG comparison.** Feed the legacy `cpg --write` and the graph-native stage the same post-context graph and source tree. Compare canonical nodes and the relationship multiset, including properties and counts. Include a fresh build, a rerun with stale edges, and a peer-root fixture showing the difference between scoped containment cleanup and graph-wide type recomputation. Keep the existing writer as the independent reference during cutover.
2. **Port AST nesting.** Extract the AST and annotation helpers into provider-free code that both implementations can use. Resolve parent and child definitions by label, path, and definition line, including async and nested definitions. Emit definition-to-definition `CONTAINS` with `via = 'ast-cpg'`. Rebuild the active root's links owned by `Function` or `Class` parents. Preserve file containment, containment from other parent types, and links belonging to peer roots. Cover roots with similar path prefixes explicitly so any legacy scope ambiguity is visible in the parity comparison.
3. **Port return-annotation type facts.** Consume `Function.signature` produced by `context` and `returns` on external functions and classes. Preserve parsing of quoted forward references, qualified terminal names, unions, generics, `Annotated`, and `Literal`, including precedence when a referenced name appears in more than one role. Preserve the legacy candidate rules and matching identities, including same-file preference, unique internal or external fallbacks, and unresolved cases. Exercise duplicate candidates before the cutover and document any lookup that depends on unspecified legacy row order. Recompute `EVAL_TYPE` graph-wide with the existing `via`, `annotation`, `type_role`, and `resolution_tier` values. Return both derivations as a single validated `StageResult` with declared reads, write claims, and CPG metadata.
4. **Cut over rebuild and preserve compatibility.** Run the CPG stage after `DeriveContext` and remove `cpg` from the default legacy suffix and its capability descriptor. Preserve the `cpg` timing key and separate boundary readback and reseed timings. Keep the standalone `python -m cerberus_bench.reflex.cpg` command and supported imports for reference runs. Move affected callers and tests with any helper extraction.

### Acceptance criteria

- **Stage parity.** Match canonical output for both `CONTAINS` and `EVAL_TYPE`. Cover nested classes and functions, async definitions, missing graph endpoints, stale edges, peer-root containment, same-name classes, ambiguous or missing targets, and internal and external return annotations. Check the exact annotation text, provenance fields, and `direct`, `union`, and `type_arg` roles. A repeat run produces the same facts and edge counts.
- **Downstream and failure behavior.** Verify that the unchanged Cypher verifier accepts the ported graph and emits the same findings. A failed CPG stage publishes nothing, leaves the input graph and any existing target intact, closes the prefix scratch driver, and prevents the verifier phase from starting. Confirm that a successful rebuild uses two scratch phases.
- **Migration gate.** Rerun the fixed full graph/revision and Relate/OCG query baselines, including relocated replay and non-ASCII positions. Run the context, runner, driver, snapshot, evidence, retrieval, and export suites, and smoke-test the standalone CPG command alongside the documented entry points. Record CPG-stage and boundary timings before moving verification.

## Slice 10 — Port verification and remove the suffix scratch phase

Run verification directly against the working graph after `DeriveCpg` and before revision stamping or publication. Keep the legacy prefix through `references` on its existing private scratch connection. With `verify` out of the suffix, rebuild can return the verified working graph without reseeding a second scratch database.

### Implementation plan

1. **Capture the pre-verification comparison.** Run the existing Cypher verifier on a private Relate copy of the post-CPG graph. Record the report totals, sampled findings, exit status, and graph stamps. Use both a valid replay input and deliberately invalid graphs. Compare findings by graph identity or canonical edge facts, retaining duplicate relationships in the comparison. Keep Relate `elementId` values local to the reference implementation.
2. **Port the three checks.** Verify `File → IMPORTS → File` against cached source imports, preserving explicit project roots, package `__init__` behavior, relative imports, and unreadable or unparseable source handling. Verify `Chunk → CHUNK_OF → Function` by same-file inclusive spans, positive overlap, and the recorded integer overlap. A valid partial overlap remains informational. Reuse the existing required-property rules for every covered relationship type. Missing and null properties fail; strings and integers must match the declared type, with booleans and floats excluded from integer fields. Preserve legacy `CALLS_RUNTIME` compatibility without introducing a required `run_id`.
3. **Preserve reports and stamps.** Return findings, uncapped per-property totals, samples capped at 100 per relationship-type/property pair, and ordered changes keyed by `EdgeKey`. Preserve endpoint and call-site sample ordering and use a stable graph-key tie-break when legacy ordering leaves rows tied. Apply the existing `reflex_verified`, `reflex_method`, and `reflex_iter` values and preserve the precedence and violation text of `typed-prop` stamps over import and span stamps. Keep unrelated properties and distinct parallel edges. Have the build reject a failing report before applying verification changes, stamping a revision, or publishing. The standalone verifier retains its existing reporting and optional diagnostic stamping behavior on invalid input.
4. **Cut over rebuild and retain compatibility.** Run the verifier after CPG through the graph-native runner. Remove `verify` from the default legacy runner and its capability descriptor, and remove the suffix scratch invocation. Keep the `verify` and `boundary_readback` timing keys. Retire `boundary_reseed` because rebuild no longer performs that reseed. Keep the standalone `python -m cerberus_bench.reflex.verify` command and supported Python imports, including the Cypher check functions used by workspace comparison. Move repository-owned callers and tests with any helper extraction.

### Acceptance criteria

- **Verifier parity.** Compare all three check families, totals and samples, failure verdicts, and canonical graph stamps against the legacy verifier. Cover relative imports, missing or malformed source, valid full and partial chunk overlaps, bad spans and types, more than 100 violations in one group, an edge failing multiple checks, and parallel edges with distinct verdicts where their inputs differ.
- **Rebuild and publication.** Assert that a successful rebuild opens and closes exactly one scratch driver for the prefix and runs verification on its resulting working graph. On verification failure, confirm the prefix driver is closed, revision stamping and publication do not run, and any existing target remains readable and unchanged. Keep the prefix descriptor checks and build CLI behavior covered.
- **Migration gate.** Rerun the fixed full graph/revision and Relate/OCG query baselines, including relocated replay and non-ASCII positions. Run the CPG, driver, snapshot, public export, and verifier regression suites. Smoke-test the standalone verifier and documented entry points. Record verification timing and the rebuild timing difference after removing the suffix.

## Slice 11 — Port SCIP external calls and stub enrichment

Move `external_scip` and `stubresolve` to sequential graph-native stages, in their current order, after the existing local stages and before `references`. Keep `references` alone on the private scratch connection. Once it completes, read back the graph and run the existing graph-native stages from `callshape` through `verify`. This slice preserves the current one-connection rebuild.

### Implementation plan

1. **Capture two stage boundaries.** Use the same decoded `ScipIndex`, source tree, and graph from the local stages to compare the legacy and graph-native external call outputs. Then compare stub enrichment on the same post-external-call input, using fixture roots with deliberately overlapping candidates to pin lookup order. Compare canonical node and edge multisets, properties, and skip or miss counts after each stage. Keep the standalone writers as independent references and retain the fixed replay and query baselines.
2. **Derive SCIP external calls.** Extract the shared logic into provider-free helpers. Reuse the existing canonical symbol check, function ownership, call-site extraction, and per-document AST-to-SCIP position conversion. Preserve classification and skip rules for in-index definitions, unknown or local symbols, parameters, and non-call occurrences. Upsert `ExternalFunction` by qualified name and preserve the caller match by path, definition line, and name. Identify `CALLS_EXTERNAL` observations by endpoints, call line, column, and SCIP provenance. Reconcile only prior SCIP-owned call edges whose callers are under the active root. Preserve LSP observations at the same call site and all out-of-root observations.
3. **Enrich external nodes from stubs.** Inject the ordered stub roots from composition. Preserve the current precedence of repository typings, site-packages, typeshed stdlib, and typeshed stubs, including distribution-aware lookup in the final root. Share descriptor parsing, AST lookup, and signature extraction with the standalone writer. Resolve the label from the actual definition, including callable descriptors that resolve to classes. Match `ExternalFunction` by qualified name and `ExternalClass` by bare name, enriching existing nodes where the legacy writer would merge them. Preserve first-match behavior, provenance and signature properties, unresolved cases, and legacy property removal when a write sets a previously populated value to null. Pass read-back checks through the model rather than relying on publication to discard null properties.
4. **Cut over in order.** Add `StageManifest` declarations and owned metadata for both stages. Run them sequentially so stub enrichment sees the external nodes already created or observed by the earlier stages. Load that graph once for legacy `references`, then resume the graph-native sequence on readback. Remove only `external_scip` and `stubresolve` from the default local rebuild's legacy descriptor table. Preserve their timing keys and supported standalone CLI options and imports, and migrate repository-owned callers and tests together.

### Acceptance criteria

- **External call parity.** Match source/callee identity, coordinates, provenance, and counts. Cover non-ASCII columns, duplicates, unresolved symbols, stale SCIP edges, LSP and SCIP observations with identical endpoints and coordinates, and a peer root. Reruns must leave the expected relationship multiset intact.
- **Stub enrichment parity.** Cover competing roots, project-independent fixture paths, package versus module candidates, functions and methods, callable classes, missing and unparseable stubs, and a previously enriched node whose optional properties change or disappear. Compare the graph and diagnostics after each stage and after the remaining legacy `references` run.
- **Rebuild and replay.** Inject a failure in either new stage and verify the scratch driver is never opened and the published target stays unchanged. A successful rebuild still opens and closes one scratch driver. Rerun the fixed full graph/revision and Relate/OCG query baselines, relocated replay, CLI smoke tests, and targeted Pyrefly checks. Record per-stage parity and timings before moving references.

## Slice 12 — Port non-call references and remove the final scratch phase

Move `references` into the graph-native rebuild immediately after stub enrichment and before `callshape`. The default local rebuild can then run from SCIP seeding through verification on the working graph. `GraphStore` still publishes and opens Relate snapshots. Standalone legacy writers and the evaluation workspaces retain their Cypher paths.

### Implementation plan

1. **Capture the pre-reference comparison.** Reuse the graph after the two Slice 11 stages and feed both reference implementations the same decoded index and source inputs. Compare canonical nodes, the internal and external reference edge multisets, and row, match, and skip counts. Include an existing graph whose references must be reconciled on rerun. Preserve the standalone Cypher writer as the parity reference.
2. **Derive non-call references.** Use the injected `ScipIndex` for identity and the Python AST for call-site exclusion and the innermost enclosing function. Preserve the existing document-position conversion and exclusions for definition occurrences, call sites, parameters, locals, namespace symbols, and occurrences outside an eligible function. Resolve internal references only when the canonical symbol has one eligible definition. Match the destination by label, name, path, line, and occurrence index. Resolve external references only to an existing `ExternalFunction` or `ExternalClass` with the matching qualified name. Preserve unknown, unparsed, and ambiguous diagnostics, including the difference between a candidate and an edge actually written.
3. **Reconcile and stamp reference edges.** Replace both reference edge families only for `Function` callers under the active root. Preserve relationships from other roots and the existing `CALLS` and `CALLS_EXTERNAL` observations. Use caller, target, line, and column as merge identity. Preserve `confidence_label`, `resolution_tier`, and each family's `source` values where the legacy writer sets them. Emit typed changes and owned metadata through `StageResult`. Exercise equivalent graphs with different edge insertion order so the removed database round trip does not become an implicit ordering dependency for later stages.
4. **Remove scratch wiring from the default local rebuild.** Run the native stages in their established order, including verification before revision stamping and publication. Remove `_legacy_scratch_run`, the remaining rebuild descriptors, and its scratch driver factory and legacy bridge dependencies. Update the local build CLI, comparison, and test callers together. Preserve the `references` timing key and retire `boundary_readback` when the readback disappears. Preserve the documented commands, the standalone `references` writer, and the Cypher contracts and adapters still used by evaluation and compatibility callers.

### Acceptance criteria

- **Reference parity.** Cover non-call reads, writes, annotations, and base-class uses inside eligible function bodies. Exercise Unicode columns, duplicate definitions and occurrence indexes, missing graph endpoints, both external target labels, unresolved and ambiguous symbols, shared callers, stale edges, and peer-root preservation. Confirm that call sites never become reference edges and reruns produce the same graph.
- **Scratch-free rebuild.** Exercise the default local build and comparison without a scratch driver or legacy bridge. Verify that stages after `references` see the expected graph and that a failed reference pass or verifier leaves an existing published artifact readable and unchanged. Root revisions, CLI output, and publication behavior must match the existing workflow apart from the retired handoff timing.
- **Migration gate.** Require stage-boundary parity against the legacy writer and rerun the fixed full graph/revision and Relate/OCG query baselines, relocated replay, and non-ASCII checks. Run driver and workspace conformance tests for the retained evaluation path, plus snapshot, exploration, evidence, retrieval, public export, and CLI smoke tests. Record the reference-stage timing and rebuild timing after the final scratch phase is removed.

## Post-migration verification

Use Slices 13 and 14 as the merge checkpoint for the scratch-free rebuild. Include the saved workspace-query fixture in the change so a clean checkout can run the gate. The other slices address verified correctness and maintainability findings independently. Use the locked bench environment and keep the pinned SCIP/LSP inputs, portable graph and revision, and Relate/OCG query baselines fixed. Run the affected tests first and the focused replay and CLI suite before closing each slice. Record any intended behavior change separately from parity-preserving fixes.

```powershell
uv run --project . --locked --extra test python -B -m pytest -o addopts= -p no:cacheprovider -k 'reflex or scip_relate' -q
```

## Slice 13 — Preserve exact snapshot endpoint identities

**Implementation.** Update `adapters/relate/snapshot.py` so the snapshot writer assigns an unambiguous storage identity to each input `NodeKey` and resolves relationships against those exact identities. A writer-local identifier or a mapping to exact inserted records can implement the join. A writer-local property must disappear before publication. Validate that each relationship row resolves to exactly one start and one end. The aggregate number of written edges cannot establish that individual rows matched correctly. Keep the store's existing temporary-file, close, hash, and atomic replace sequence.

**Acceptance criteria.** Reproduce the omitted `occurrence_index` case, the empty external `qualified_name` case, and a single batch where a double match offsets a missing match. Assert the full node and relationship multisets after reopening, including endpoints, relationship properties, and parallel edges. An invalid endpoint fails publication before replacement and leaves the previous target readable. Include `workspace-queries.normalized.json` in the reviewed change and verify the clean-checkout replay gate, preserving the saved OCG capability failures.

## Slice 14 — Restore CLI composition and error handling

**Implementation.** Move local build wiring into `cli/build.py`. Keep `python -m cerberus_bench.reflex.pipeline` working through a thin composition wrapper that injects the SCIP generator, decoder, and store while preserving its own argument contract. Keep `build --target` and the supported legacy `build` branch working through their existing contracts. Share CLI handling of missing, unstamped, unreadable, and stale snapshot errors across capture, retrieval, and inspection. Give a missing publication parent a clear error while retaining the current requirement for an existing target directory. Validate `gate --decider --write` output arguments before starting evaluation.

**Acceptance criteria.** Exercise real build dispatch with a pinned `--scip` input and test generator dispatch with an injected generator. Check help, valid arguments, exit codes, and module forwarding for the supported commands. Exercise both reference lookup and `open` failures, and check that the invalid gate invocation exits before creating a provider. Keep the CLI-facing adapter construction out of the application pipeline.

## Slice 15 — Repair stage reconciliation and input declarations

**Implementation.** Reconcile `scip-enrich` `INSTANTIATES` and `INHERITS` edges even when the source produces zero replacement rows. Preserve peer-root and other provenance edges. Choose one root resolution rule at application entry and make stage callers consume the normalized path. Keep the legacy CLI interpretation at composition. Audit manifests by tracing the graph facts and external inputs that each stage actually reads, including later verification of reference edges and call-shape consumption of SCIP external calls. Carry artifact availability from the runner instead of relying on a second hand-written list. Fix the top-level package calculation in import verification with a focused fixture. Prefer explicit or platform-correct stub roots and normalize checkout-local `stub_path` values, including repository typings and platform-specific site-packages paths, in portable revision input. Preserve the existing bare-name `ExternalClass` identity for this slice and document the collision case for any future identity migration.

**Acceptance criteria.** Test removing the last instantiation, the last internal inheritance, and an old external base in an external-only graph. Exercise direct stage calls and CLI builds with relative paths from a different working directory. Validate missing inputs and an out-of-order stage before it writes. Compare stub-enriched portable graphs across relocated roots and both site-packages layouts. Record any revision format change explicitly and retain the established replay gate. Add a top-level relative-import regression before changing the verifier's package rule.

## Slice 16 — Harden evidence ingestion and runtime capture

**Implementation.** Validate trace and proposal envelopes before applying changes. Check row and citation shapes, call coordinates and counts, and allowed proposal endpoint labels. Revalidate a bound analyzer result when applying it to a reader, including base revision, source fingerprint, and matched endpoints. Preserve per-run evidence and document the revision-level `runtime_status` rule for mixed runs before changing it. Treat an incomplete signature worker response or a nonzero worker exit as a capture failure unless the response explicitly marks partial completion. Keep one stdlib-only signature probing implementation and retain the supported import path. Use `RemoveProp` where a missing runtime signature field clears a prior value, and cover runtime positional-only parameters in the arity fallback. Correct the optional legacy annotation prompt to use the caller's name.

**Acceptance criteria.** Exercise malformed envelopes and rows, non-list citations, disallowed endpoints, stale bindings, and a worker that emits one response then fails. Failed application leaves an existing target intact. Assert stable runtime evidence and property coverage across publish and reopen, including cleared signature properties. Replace the tautological evidence assertion and the fallback comparison of an incorrect edge key with direct before/after and edge-identity assertions. Test the annotation caller mapping with a fake session and keep valid saved artifacts replayable.

## Slice 17 — Harden retrieval and symbol lookup

**Implementation.** Require a stamped graph for indexing and verify the recorded provider, model, and dimension fields before querying. Compare query width against the recorded dimension as well as the stored vectors. Define how incomplete indexes are reported and validate reranker output before indexing into candidate rows. Keep exact cosine scoring and tie order. In symbol exploration, prioritize exact name or qualified-name matches and search repository-relative paths where available. Preserve meaningful ambiguity between distinct keys and document how an empty term and explicit path or label filters behave.

**Acceptance criteria.** Cover missing, partial, and inconsistent index metadata, missing vectors, and duplicate, negative, or out-of-range reranker indices. Verify that query failures do not alter the opened snapshot and preserve deterministic rankings on valid inputs. Reopen a relocated graph and show that checkout-directory substrings do not drown out exact symbol matches. Check identical names across files and preserve traversal from the selected `NodeKey`.

## Slice 18 — Finish dependency boundaries and resolve typing diagnostics

**Implementation.** Move shared provider-free helpers out of legacy command modules as their last application callers migrate. Isolate LSP initialization and replay behind a typed port and inject the fresh-client factory. Move workspace selection and child-process wiring into evaluation composition, and move analyzer contracts and evidence types to their owning layers. Move snapshot statement emission and identifier handling out of the legacy driver helper, using the smallest compiler interface the current callers need. Make index validation return a domain error from application code and translate it at the CLI. Review whether path-to-reference lookup belongs on a dedicated local adapter interface, and keep supported imports while migrating callers. Preserve the documented first-iteration result materialization contract and audit driver error types against their callers. Add `Sequence` or `Parallel` composites only when a use case needs nested execution through the stage interface.

**Acceptance criteria.** Land the LSP, evaluation, analyzer, and Cypher compiler moves as separate changes with import, command, and parity checks. Assert dependency rules for concrete modules and package initializers, including the documented cross-port exception. Resolve actionable Pyrefly diagnostics without blanket suppressions and track any remaining checker-internal errors separately. Verify subprocess evaluation still selects and injects the intended factory. Fix the broken README proposal link and keep the large local benchmark outputs and backup outside the source change. Check line endings in the diff. Keep `igraph` tied to a deliberate analytics workstream rather than implying this cleanup already uses it at runtime.

## Slice 19 — Stabilize graph reads and measure execution costs

**Implementation.** Make the working graph's read contract enforceable so a stage or reader cannot mutate cached graph records through a returned map. Establish one materialized input per parallel batch when needed. Measure cumulative op-log replay and traversal rescans with the pinned graph and a larger declared workload before changing their implementations. If those costs are material, compact at a measured boundary and index adjacency for graph exploration. Preserve edge identities and operation order, including detach deletion followed by another operation.

**Acceptance criteria.** Attempts to mutate reader data cannot alter a later read or a sibling stage's input. Compare sequential and parallel output, failure isolation, traversal direction and depth, and parallel edge multiplicity against the existing tests. Report measured rebuild and exploration costs before and after any optimization, including the graph size and the scope of each timing. Keep Neo4j/GDS and GraphQL benchmark work separate from these fixes, along with retirement of any live Neo4j workflow that still has consumers.

## Slice 20 — Enforce a Cypher-representable Op and property contract

**Implementation.** Lock down `model/graph/changes.py` and the shared identifier/key rules so in-memory Python operations cannot silently diverge from Cypher semantics. Define an explicit mapping from every `Op` variant (`UpsertNode`, `UpsertEdge`, `SetProp`, `RemoveProp`, `DeleteEdges`, `DeleteNode`) to its required Cypher effect. Forbid `None` values in `SetProp` so property removal flows strictly through `RemoveProp` (matching Cypher, where setting `null` deletes the property). Restrict property values to Cypher-representable scalars and homogeneous lists, keeping `bool` distinct from `int` and rejecting `dict`, mixed-type lists, and non-finite floats (`NaN`, `Inf`). Ensure `NodeKey` and `EdgeKey` reject or unambiguously normalize omitted/`None` identity fields and preserve explicit identity for parallel edges. Route labels, relationship types, and property keys through validated identifier helpers (`cypher/idents.py` or a shared pure validator) rather than raw interpolation. Keep `model/` free of provider and driver imports.

**Acceptance criteria.** Test accepted and rejected property types (including `bool` vs. `int`, non-finite floats, nested dicts, and mixed-type lists), `SetProp(..., None)` rejection vs. `RemoveProp` acceptance, invalid identifiers, and nullable/empty key components. Add an exhaustive dispatch check over the `Op` union so adding a new `Op` variant fails loudly until its Cypher mapping is declared. Confirm no runtime behavior or replay baseline regresses for valid existing graphs.

## Slice 21 — Add an incremental Op-batch Cypher compiler

**Implementation.** Extend `cypher/compiler.py` with an incremental `Op`-batch compilation interface (e.g., `compile_ops(ops, dialect=..., capabilities=...)`) alongside `compile_snapshot`, emitting parameterized statements without executing them. Select the emitter via the existing dialect Strategy dispatch (`cypher25` now; document the registration point for a future `cypher5` emitter without implementing Cypher 5 yet). Preserve strict operation order for dependent writes in the same batch (e.g., `DeleteNode` followed by `UpsertNode` or `SetProp` on the same key, and `SetProp` followed by `RemoveProp`). Gate `UNWIND` batching behind the declared `CypherCapabilities` flag, with ordered parameterized per-op fallback when batching is unavailable. Emit exact per-row identity resolution and cardinality checks for targeted writes (`SetProp`, `RemoveProp`, `UpsertEdge`, `DeleteEdges`) so a double-match cannot mask a missing match in aggregate counts. Map `DeleteNode` to `DETACH DELETE` with missing-key no-op semantics matching `GraphView`.

**Acceptance criteria.** Verify compiled statements and bound parameters for every `Op` variant, ensuring all data values are parameterized and only validated identifiers appear in query text. Test dependent op ordering (`DeleteNode` → `UpsertNode`, `UpsertNode` → `UpsertEdge`, `SetProp` → `RemoveProp`), `UNWIND` capability toggling, and cardinality-mismatch detection. Verify `cypher/` still imports only `model/` and `ports/`. Keep full-snapshot compilation (`compile_snapshot`) intact and unchanged for `GraphStore.publish`.

## Slice 22 — Verify Python-vs-Cypher parity with a differential Op harness

**Implementation.** Add a test-owned differential harness under `bench/tests/` that feeds the same initial `GraphSnapshot` and ordered `Op` sequence into both (a) the in-memory working graph (`GraphView`) and (b) a private Relate scratch database via `compile_ops` and `CypherDriver.transact(...)`. Read both resulting graphs back into canonical portable form and assert exact equality of nodes, edges, multiplicity, and properties. Cover adversarial sequences: parallel edges with identical endpoints, `DeleteNode` with incoming, outgoing, and self-loop edges, repeated no-op deletes, `RemoveProp` vs. absent properties, `bool` vs. `int` properties, non-ASCII string values, and mid-batch failure verifying Cypher transaction rollback leaves both sides unchanged. Also compare applying a snapshot's ops incrementally against publishing via `compile_snapshot`. Keep the harness dialect-parameterized so a future `cypher5` / Neo4j Aura emitter must pass the same suite.

**Acceptance criteria.** Pass differential parity across all `Op` variants and adversarial sequences against Relate, with confirmed transaction rollback parity on mid-batch error and confirmed equivalence between incremental op application and `compile_snapshot` publication. Keep the harness scoped to tests (no test helpers in production packages) and document it as a required check whenever `model/graph/changes.py`, `app/pipeline/working_graph.py`, or `cypher/` changes.

## Slice 23 — Retire Aura Data API, GraphRAG, and GDS leftovers

**Implementation.** Remove `datapi.py`, `datapi.graphql`, and `graphrag.py` (leaving them in Git history as noted under Compatibility and retired code). Update `tests/test_reflex_regressions.py` and `tests/test_reflex_public_exports.py` to remove references to `datapi.read_graph` and `graphrag.main`, and update `README.md` to drop the retired `datapi.py` reference. Keep `gds.cypher` paired with `build.py --gds` (`build.py:87,120`): either retire both together (and update `README.md`) or keep both until the `--gds` flag is dropped.

**Acceptance criteria.** Confirm `rg -n "\b(datapi|graphrag)\b" cerberus_bench tests` returns no active code or test imports (and no `gds.cypher` reference if retired together). Run `tests/test_reflex_public_exports.py`, `tests/test_reflex_regressions.py`, and the scoped Reflex suite (`-k 'reflex or scip_relate'`). Leave `AURA-gds-bench-results.md` untouched as historical benchmark output.

## Slice 24 — Retire the `pilot.py` compatibility façade

**Implementation.** `pilot.py` has no production callers outside itself and remains solely as a compatibility façade for `tests/test_reflex_pilot.py`, `tests/test_reflex_pilot_local.py`, and `tests/test_reflex_public_exports.py`. Migrate both pilot test files onto `app/pipeline/runner.py` and the graph-native stages under `app/pipeline/stages/`, preserving the same behavioral assertions (sequential/parallel execution, manifest validation, failure isolation, and verifier checks). Remove `cerberus_bench.reflex.pilot` from the public export table, then delete `pilot.py`.

**Acceptance criteria.** Confirm no imports of `cerberus_bench.reflex.pilot` remain outside `DESIGN.md` or historical fixtures. All migrated pilot assertions pass against `app/pipeline/runner.py` and `app/pipeline/stages/`, alongside `tests/test_reflex_public_exports.py` and the scoped Reflex suite.

## Slice 25 — Consolidate duplicate runtime subprocess modules

**Implementation.** `adapters/runtime/worker.py` (`_runtime_worker.py`), `runtime_sig.py` (`_runtime_worker.py`), `adapters/runtime/tracer.py` (`cerberus_bench.reflex._tracer`), and `trace.py` (`cerberus_bench.reflex._tracer`) still invoke the root-level runtime scripts rather than the adapter copies. Retarget those callers onto a single canonical stdlib-only implementation under `adapters/runtime/`, preserving interpreter isolation and subprocess behavior. Only after all callers and tests run against the single copy, delete the superseded root-level `runtime_probe.py`, `_runtime_worker.py`, and `_tracer.py` modules.

**Acceptance criteria.** Exercise signature probing and trace capture through both the adapter entry points and the remaining CLI commands, including worker failure handling and non-default interpreter paths. Verify no stale references to the deleted root runtime modules remain. Pass the runtime, evidence, and scoped Reflex suites.

## Slice 26 — Relocate pure `_*.py` stage helpers under `helpers/`

**Implementation.** `_cpg.py`, `_external_scip.py`, `_references.py`, `_stubresolve.py`, and `_verify.py` are **not** dead code: they contain pure helper logic actively imported by `app/pipeline/stages/derive_*.py` as well as the standalone legacy writers. Move them out of the flat `reflex/` root into `helpers/` (without changing their behavior), updating `app/pipeline/stages/derive_*.py`, any remaining standalone writers, and tests (`test_reflex_stage_reconciliation.py`) in the same change.

**Acceptance criteria.** Confirm all `app/pipeline/stages/derive_*.py` modules import from `helpers/` with no imports back to flat `reflex/_*.py` paths. Pass the stage parity, public export, and scoped Reflex suites with identical canonical graph output and replay baselines.

## Slice 27 — Retire `relate_session.py`, `ports/legacy/`, and `adapters/legacy/`

**Implementation.** Migrate the remaining callers of `relate_session.connect(...)` (`calls.py`, `imports.py`, `params.py`, `spans.py`, `enrich.py`, `external.py`, `workspace.py`, `workspace_write.py`) and the stage-parity test files (`test_reflex_call_shapes.py` through `test_reflex_stage_reconciliation.py`, `test_reflex_comparison.py`, `test_reflex_workspace_write.py`, `test_reflex_regressions.py`, `test_reflex_treeloom.py`, etc.) onto `CypherDriver` / `adapters/relate/` or test-owned fakes under `tests/support/`. Keep any Cypher-parity test doubles needed by Slices 20–22. Once no caller imports `relate_session`, `ports.legacy`, or `adapters.legacy`, delete all three and update `tests/test_reflex_public_exports.py`.

**Acceptance criteria.** Confirm zero remaining imports of `relate_session`, `ports.legacy`, `adapters.legacy`, `cypher_compat`, `LegacyDriver`, `LegacySession`, or `LegacyStageDescriptor` outside historical docs. Verify evaluation workspaces, standalone writers you choose to retain, and the full scoped Reflex suite pass with parity intact.

## Snapshot contract

`GraphSnapshot` is the materialized model value containing node and edge records and `base_revision: GraphRevision | None`. Only unstamped intermediate build snapshots and readers may have `base_revision is None`. `GraphStore.publish` rejects a snapshot with no base revision before writing anything, and evidence binding rejects one before binding any claim. `SnapshotTarget` describes where to publish, and `SnapshotRef` is the opaque reference returned after publication succeeds. Opening a reference resolves the published artifact and gives the reader one stable snapshot with a base revision. If a destination has since been replaced, reject a reference to its previous artifact unless the store retained that artifact. Runtime-enriched and embedding snapshots can share a base revision while referring to distinct publications.

## Stage metadata and groups

`model/pipeline/stage.py` owns `StageContext(root: Path, scip: ScipIndex | None)`, `StageResult`, `StageManifest`, and `WriteClaim`. `ports/pipeline/stage.py` owns the `Stage` contract and imports its input and result types. Composition injects an LSP factory into the external-call stage directly, preserving a fresh client per stage run.

- `produces` names artifacts that satisfy later stage dependencies. `meta_keys` declares owned metadata keys. A stage may emit only keys it declares. Use stage-qualified keys by default.
- Each key has one owner per run. Reject duplicate ownership in either execution mode, even when values would match. A stage cannot overwrite a key from an earlier stage. Metadata from an earlier build can enter the new run as input and is separate from the new run's output.
- Sequential stages read the graph after prior changes. Parallel stages read the same input and publish their changes and metadata in declared order only after all members succeed and their outputs validate.
- Groups expose the union of child `produces`, `writes`, and `meta_keys`. Compute `needs` from the children's declared inputs. In a sequence, an earlier child can satisfy a later child's input. In a parallel group, every input must be supplied to the group before it runs. Nested groups follow the same rules.

Implement and verify metadata ownership, conflict detection, and nested manifest rollup before adding the executable `Sequence` and `Parallel` composites.

## Ingestion and evaluation wiring

CLI composition roots, including `cli/main.py`, `cli/build.py`, and `cli/memory_probe_child.py`, create adapter instances. Application stage and use-case constructors receive their dependencies through ports or factories, including `ScipGenerator`, `ScipDecoder`, `WorkspaceFactory`, the LSP factory, and `GraphStore`.

`app/pipeline/build.py` accepts a `ScipGenerator` and `ScipDecoder`. For a source tree it calls `generate(root)` and for a supplied index it calls `decode(path)`. Both paths call the same rebuild function with a `ScipIndex`, which it passes to stages. `cli/build.py` wires the Pyrefly generator and SCIP decoder. `cli/evaluate.py` supplies the same decoder to `app/evaluation/comparison.py`, where `pinned_comparison_inputs(..., decoder=...)` calls `decode(path, root_rebind=root)` before source consistency checks. Comparison carries the decoded index in `ComparisonInputs` and passes it directly to rebuild.

Both evaluation processes use the `WorkspaceFactory` port. The parent receives its factory and the child command from composition. The subprocess request carries the engine name and probe inputs. `cli/memory_probe_child.py` selects and injects the matching workspace factory before invoking the probe body in `app/evaluation/memory_probe.py`.

## Shared behavior and dialects

Cypher driver and result methods are abstract. Adapter conformance tests cover first-or-`None` results, draining, result lifetime, and transaction rollback. Keep provider-specific resource handling in its adapter and traversal in the graph query implementation over `GraphReader`. Add shared functions where actual callers need them. The design has no `base/` layer. Document how to plug in a dialect in `cypher/compiler.py` and add its implementation when needed. Compiling incremental changes is scoped to Slice 21, keeping the `cypher25` seam ready for a future `cypher5` / Neo4j Aura emitter.

## Compatibility and retired code

Keep thin `python -m` forwarding modules for `cerberus_bench.reflex.build`, `.evidence`, and `.retrieval`, the entry points documented in the Reflex README and research guide. Preserve their argument and exit behavior. Migrate repository-owned calls to `.nodes`, `.pipeline`, and the other internal stage or worker modules in the slice that moves them. Test imports should move with the corresponding code.

Keep `python -m cerberus_bench.reflex.inspect` as the exploration entry point after its slice 3 cutover. Document the new `--base` snapshot argument for callers of the former Neo4j-backed command.

`app/retrieval/retrieval.py` owns semantic indexing and querying through `semantic_vector` properties. Remove the old Neo4j vector writer and keep `datapi.py`, `graphrag.py`, `gds.cypher`, and `datapi.graphql` in Git history. `model/graph/ontology.yaml` is the sole canonical ontology. `resources/schema.md` documents the schema.

## Public Python exports

After Slice 4, review the Python import surface before porting more legacy Cypher stages. Inventory documented imports and repository callers first. Preserve supported imports, and migrate repository-owned callers and tests together when an internal import path changes.

- Declare `__all__` in package façades such as `model.graph` and `ports.graph` to enumerate their intentional re-exports. Review the lists already present before adding new ones.
- For compatibility modules, list the Python names the module promises to keep available. Verify `python -m` forwarding separately, including its argument and exit behavior.
- Add `__all__` to a stage, adapter, or helper module only when it offers a deliberate import surface. Keep package initializers free of provider imports and construction where the dependency rules require it.

`__all__` documents public exports and controls wildcard imports. Explicit imports can still access other module attributes. Check dependency rules separately. The cleanup is complete when tests exercise the supported import paths and the documented module commands continue to work.
