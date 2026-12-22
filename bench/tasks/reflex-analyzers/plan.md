# Reflex integration plan for Treeloom and OCG

## Roles and first release

| Tool | What Reflex asks it for | Initial integration |
| --- | --- | --- |
| **Treeloom** | Source-anchored syntax, control-flow, and def-use facts. Best-effort call targets are also useful as candidates. | Use the `rdwj/treeloom` CPG library already locked to 0.9.0. Import Python declarations as endpoint references, then project call candidates and selected flow relations. [Pinned dependency](../../uv.lock) · [Treeloom 0.9.0](https://pypi.org/project/treeloom/0.9.0/) |
| **OCG** | An in-memory Cypher workspace to evaluate selected Reflex queries and compare execution with Relate. | Interpret OCG as the `ocg` OpenCypher Graph package. Start with a read-only parity lane, then allow explicit selection for compatible write stages. The working assumption is that Relate remains the snapshot publisher and public query surface. [OCG API overview](https://docs.rs/crate/ocg/latest) · [OCG 0.4.6 Windows wheels](https://pypi.org/project/ocg/0.4.6/) |

The initial coverage is Python, matching Reflex's current source and identity contracts. The existing [static rebuild](../../cerberus_bench/reflex/pipeline.py), [revision-bound evidence](../../cerberus_bench/reflex/evidence.py), and [publication boundary](../../cerberus_bench/reflex/publish.py) are the integration points. A normal rebuild continues to produce a full verified base graph from fresh inputs. Treeloom produces an optional artifact, and a selected OCG workspace is created fresh for its invocation.

## Priority

**First milestone: Treeloom evidence and OCG workspace evaluation.** They answer different questions and can be developed in parallel. Treeloom has the highest expected leverage on graph coverage because it can supply statement-level control-flow and def-use evidence that the current Reflex graph does not expose. OCG has the highest expected leverage on the Cypher working path. It can be evaluated against the existing graph with no analyzer changes. The current publisher batches writes to Relate, so an OCG experiment must measure workspace execution and the final Relate flush separately. [Treeloom CPG layers](https://pypi.org/project/treeloom/0.9.0/) · [OCG workspace capabilities](https://docs.rs/crate/ocg/latest) · [Current publisher](../../cerberus_bench/reflex/publish.py)

## Shared analyzer interfaces

The names below are proposed Reflex interfaces. The version-specific vendor API remains inside the adapter.

| Interface | Inputs | Output and contract |
| --- | --- | --- |
| `SourceSnapshot` | Repository or project identifier, normalized root-relative file manifest, source bytes or immutable checkout reference, language, test inclusion, and file selection policy. | Stable `source_fingerprint` for the same selected files, paths, and contents. Keep absolute roots as diagnostic metadata. Analysis dependencies, stubs, interpreter, and grammar versions belong in the producer environment fingerprint. |
| `AnalyzerRequest` | `SourceSnapshot`, enabled capability names, producer configuration, and execution budget. | Complete description of a requested capture. The request can be used before a base revision exists. |
| `AnalyzerAdapter.capture` | `AnalyzerRequest` and tool-specific services. | `AnalyzerArtifact` with provenance, coverage, diagnostics, and raw payload. Effects such as running a tool or reading a staging directory are owned by this interface. |
| `AnalyzerArtifact` | Artifact schema version, analyzer name and version, adapter mapping version, environment and config fingerprints, source fingerprint, raw payload reference or digest, run outcome, and optional base revision. | Portable capture. Separate attempted, analyzed, skipped, and failed files. Distinguish an empty successful capture from a partial or failed one. Elapsed time and original machine paths are metadata outside semantic equality. |
| `AnalyzerAdapter.normalize` | One captured artifact and the matching source manifest. | Immutable `EvidenceBatch` of producer-scoped endpoint references, claims, and diagnostics. Replay uses captured data and never invokes the upstream analyzer. |
| `bind_evidence` | Verified base `GraphView`, its revision and source manifest, and an `EvidenceBatch`. | `BoundEvidence` with matched endpoints, unresolved or ambiguous endpoints, and provenance. A source fingerprint mismatch or an explicitly supplied different base revision fails the entire binding. |
| `apply_evidence` | Base or enriched `GraphView` and verified, revision-bound evidence. | Updated view through the existing graph-to-graph contract. Evidence is idempotent within a revision. Graph publication uses Reflex's existing single writer. |

### Identity and claim contract

| Record | Required fields and semantics |
| --- | --- |
| `SourceSpan` | Root-relative path plus zero-based half-open UTF-8 byte offsets into captured source, when the producer provides enough detail. Missing ends and line-only positions remain explicitly imprecise. Retain the original location and coordinate convention. |
| `EndpointRef` | Producer-local ID, entity kind, optional symbol or qualified path, optional source span, and owning declaration when available. Foreign IDs stay in the artifact namespace. |
| `EndpointBinding` | `matched`, `ambiguous`, or `unresolved`; the canonical Reflex node key for a match; candidate keys and reason for ambiguity. Prefer an exact source/declaration match. A scoped name match must be unique and compatible with the available position and kind. |
| `EvidenceClaim` | Stable claim ID, producer and engine provenance, relation kind, endpoint references, optional call-site span, granularity, and raw record reference. Candidate targets, control-flow relations, and def-use facts retain their distinct meanings. |
| `EvidenceBatch` | Artifact identity, canonical claim ordering, and coverage and diagnostics payloads. Canonical ordering is independent of vendor iteration order. Distinct producers reporting the same relationship retain distinct provenance. |

Store the initial claim records through the existing `ReflexEvidence` publication boundary. Give each materialized claim a stable ID scoped to its producer, semantic identity, and base revision. Analysts can find supporting or competing claims via the bound Reflex endpoints and inspect related candidates by granularity. Flow endpoints that lack a canonical Reflex node stay source-anchored in the evidence record. Use the existing `CALLS`, `CALLS_EXTERNAL`, and `CALLS_RUNTIME` relationships when reading base evidence for comparison. Imported candidates remain separate from those relationships. A query for an unresolved target can return diagnostics and the raw reference without creating an invented symbol.

## Tool-specific interfaces

### Treeloom adapter

| Boundary | Contract |
| --- | --- |
| Capture input | The exact Python file set in `SourceSnapshot`, grammar version, requested CPG layers, and capture budget. Preserve the configured source root for portable relative paths. |
| Raw payload | A version-stamped CPG serialization or equivalent typed export from the locked library. The adapter owns the translation from Treeloom's node and edge kinds. [Treeloom API](https://github.com/rdwj/treeloom#api-overview) |
| First normalized projection | Call-site-to-callable candidates with site spans where available, plus intraprocedural control-flow and def-use relationships with an owning declaration and both endpoint spans. Report unsupported graph kinds and missing positions in coverage. |
| Comparison | A Treeloom call can corroborate the same site and target when both bind. A statement-level flow relation remains distinct from any existing function-level relation. Preserve raw parser locations for decorators, nested functions, and multiline expressions. |
| Acceptance | A fixture with nested functions, a branch, a local assignment/use, and a multiline call yields replayable claims. Repeat with a multibyte identifier and with an unsupported or malformed file. Verify that the Python grammar and exact source selection work in the locked environment. |

### OCG workspace interface

| Boundary | Contract |
| --- | --- |
| `WorkspaceFactory.open` | Accept engine selection and configuration. Return an empty invocation-local workspace or a typed unsupported-engine error. Relate is the baseline and publishing engine. |
| `Workspace.seed` | Accept a materialized `GraphView`. Preserve labels, properties, direction, parallel relationships, and Reflex identities. Bulk loading is an optional capability of the adapter. |
| `Workspace.execute` | Accept an existing authored Cypher query, typed parameters, and a read/write designation. Return named rows or typed diagnostics. Expose only capabilities exercised by Reflex. Engine element IDs are valid within one workspace and are excluded from published identity. |
| `Workspace.snapshot` | Recover a detached `GraphView` with the same semantics as the Relate workspace output. Native OCG objects and storage details stay local to the adapter. |
| `Workspace.close` | Release the invocation's resources. An engine error prevents publishing that invocation's result. |

The [current session adapter](../../cerberus_bench/reflex/relate_session.py) is the compatibility reference for query parameters, result iteration, result consumption, and stage-owned session scopes. Test OCG against the **actual Reflex query families** before declaring them supported: parameter maps and lists, `UNWIND`, `MERGE`, scoped deletes, variable-length inheritance traversal, `properties` and `labels`, edge lookup via workspace element IDs, and required-property verification. Treat vendor-wide Cypher compatibility as documentation and the conformance suite as the acceptance check. In a hybrid build, transfer a detached view at an explicit verified boundary if a stage still needs Relate. Report the actual engine used and any capability failure. [OCG API overview](https://docs.rs/crate/ocg/latest)

## Operator interfaces and timing

| Operation | Proposed contract |
| --- | --- |
| Capture Treeloom evidence | Select the snapshot, Treeloom settings, and an output destination. Return artifact identity, coverage, diagnostics, and capture time. |
| Replay and publish evidence | Select a base `.rl` snapshot, a saved Treeloom artifact, and an enriched snapshot target. Bind the batch to that revision, apply it, verify, and publish. The base graph can be traversed during capture. |
| Select workspace | Specify Relate or OCG for the eligible query suite or build segment. Workspace evaluation can run independently of the Treeloom capture. Unsupported OCG operations are visible in the result, with Relate available as an explicit alternative. |
| Compare and measure | Report capture, normalization, identity binding, workspace seed, Cypher execution, verification, and publication timings. Report total wall time separately from summed stage durations. Use the same captured inputs for timing and parity. Include peak memory, covered files, matched and unresolved endpoints, and new, agreeing, or conflicting candidate facts by producer and granularity. |

## Release checkpoints

1. **Evidence interface:** replay fixtures prove source-revision binding, canonical identities, unknown preservation, and unchanged base-fact semantics.
2. **Treeloom evidence and OCG read parity:** deliver two independent slices. Treeloom produces queryable evidence. A fresh OCG workspace seeded from the same base view produces the same normalized query results as Relate for the selected queries. Record coverage gains, tested versions, and which query families each engine passes.
3. **OCG write parity:** select a bounded derivation segment only after its queries pass. Compare complete node, edge, property, and provenance outputs, and exercise failure before publication. Evaluate engine timings before expanding the segment.
4. **Handoff:** use the [acceptance checklist](todo.md). Keep graph additions attributable to Treeloom and engine selection attributable to each run.
