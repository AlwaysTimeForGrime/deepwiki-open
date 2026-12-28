---
title: "Reflex static analyzer port, layer separation, and boundary hardening"
description: "Complete Slice 18's layer separation for static analyzers by introducing ports/analyzers/, moving TreeloomAdapter to adapters/analyzers/, moving evidence binding to app/evidence/analyzers.py, and hardening object boundaries under Pyrefly strict."
date: 2026-12-25
keywords:
  - reflex
  - analyzers
  - treeloom
  - ports-and-adapters
  - gof
  - typing
  - slice-18
label: adr-0012
---

# Reflex static analyzer port, layer separation, and boundary hardening

- **Status:** Accepted
- **Decision owner:** Reflex / Evaluation Bench (`bench/cerberus_bench/reflex`)
- **Consulted:** Project Owner (Sol)
- **Supersedes:** none
- **Related:** [Reflex DESIGN.md](../../bench/cerberus_bench/reflex/DESIGN.md), [ADR 0011](0011-reflex-neo4j-cypher-adapter.myst.md), [Bench Pyrefly Config](../../bench/pyrefly.toml)

## Context and Problem Statement

Reflex's optional static-analyzer pipeline lets external code-analysis tools (such as `treeloom`, and potentially `pycg` or `pyan3` declared in `bench/pyproject.toml`) capture raw analysis artifacts against a deterministic `SourceSnapshot`, normalize them offline into portable `EvidenceClaim`s, bind endpoints to a stamped `GraphReader` without altering compiler-derived structure, and materialize append-only `ReflexEvidence` nodes and `EVIDENCE_ENDPOINT` edges.

In [DESIGN.md](../../bench/cerberus_bench/reflex/DESIGN.md) (Slice 18), value contracts (`AnalyzerArtifact`, `EvidenceBatch`, `EvidenceClaim`, `EndpointRef`, `EndpointBinding`, `BoundEvidence`, `SourceFile`, `SourceSpan`) moved into `model/evidence/contracts.py`, `apply_evidence` revalidation was hardened in Slice 16, and `EndpointBinding.status` dispatch was made exhaustive in Slice 28. However, the rest of the Slice 18 layer split was left unfinished:

1. **Inverted and tangled module boundaries:** `treeloom_adapter.py` sits at the flat `reflex/` root, imports third-party `treeloom` directly outside `adapters/`, and imports `SourceSnapshot` and `AnalyzerRequest` from `analyzers.py`—which in turn imports `app.evidence`, `app.pipeline.working_graph.GraphView`, and `helpers.sources`. An adapter thus transitively depends on `app/`.
2. **Missing port contract:** `ports/analyzers/` does not exist. There is no `Protocol` defining what a static analyzer implements (`capture`, `normalize`), so future analyzers have no formal port to target.
3. **Cross-layer `SourceSnapshot.from_indexed_view`:** `SourceSnapshot` lives alongside binding logic and couples its `from_indexed_view(view: GraphView)` classmethod directly to `app.pipeline.working_graph` and `app.evidence.indexed_python_files`, even though `ports/analyzers/` under `DESIGN.md` may import only `model/` (and not `app/` or `ports/graph/`).
4. **Name ambiguity with `app/evidence/`:** `app/evidence/capture.py` already exports `apply_evidence(...)` (re-exported via `app/evidence/__init__.py`) for runtime trace/signature/proposal envelopes, while flat `analyzers.py` exports a differently typed `apply_evidence(view, revision, bound)` for analyzer batches. Moving analyzer binding/materialization into `app/evidence/analyzers.py` would collide directly with `app.evidence.apply_evidence` unless renamed.
5. **Unhardened `Any` boundaries:** `model/evidence/contracts.py`, `analyzers.py`, and `treeloom_adapter.py` were not included in the recent `a403413` object-boundary hardening commits and still accept or return `Any` across manifest maps, `producer_config`, raw Treeloom JSON payloads, and helper signatures.

How should Reflex finish separating static analyzers into clean `ports/`, `adapters/`, and `app/` layers—following `DESIGN.md`, GoF adapter/strategy boundaries, and strict Python 3.14 typing—while preserving deterministic replay and digest compatibility for existing artifacts?

## Decision Drivers

- **Strict `DESIGN.md` layer compliance:**
  - `model/evidence/` imports only `model/` (and stdlib).
  - `ports/analyzers/` imports only `model/evidence/` and its own port package (zero `app/`, `adapters/`, or cross-port `ports/graph/` imports).
  - `adapters/analyzers/` imports only `ports/analyzers/` and `model/evidence/`, and is the sole home for provider-specific analyzer imports (`treeloom`, etc.).
  - `app/evidence/` owns graph-view binding, endpoint resolution, and materialization (`ports/` + `model/` + `helpers/`).
- **Zero-churn GoF boundaries:** Introduce a single structural `StaticAnalyzer` `Protocol` (**Strategy** / **Object Adapter**) in `ports/analyzers/` without gratuitous ABC hierarchies or `BaseAnalyzer` inheritance, and defer third-party `treeloom` imports into `capture()` so `normalize()` works even when `treeloom` is absent.
- **Frozen digest and artifact parity:** Moving types, refactoring `TreeloomAdapter`, and tightening boundary types must preserve exact `source_fingerprint`, `artifact_id`, `claim_id`, `materialized_claim_id`, `stable_json` output, and `ReflexEvidence` / `EVIDENCE_ENDPOINT` canonical graph output against a pre-refactor golden fixture.
- **Modern Python 3.14 typing ([typing.python.org/en/latest/spec/](https://typing.python.org/en/latest/spec/)) under Pyrefly `strict`:** Replace internal `Any` seams with `object`, `Mapping[str, object]`, closed JSON/property value aliases, `TypedDict` / runtime narrowing helpers, `@override` (where subclassing) or structural `Protocol` conformance, `RelPosixPath` branding, and `assert_never`.
- **Clean caller migration (intentional import break):** Zero production modules import flat `analyzers.py` or `treeloom_adapter.py` (only five test files do), allowing a clean move and explicit removal of those two compatibility-table exports without permanent reverse-dependency shims.

## Considered Options

- **Option 1: Full Layer Split (`ports/analyzers/` + `adapters/analyzers/` + `app/evidence/analyzers.py`) + Boundary Hardening & Clean Retirement of Flat Modules (Selected)**
  - Create `ports/analyzers/` (`StaticAnalyzer`, `AnalyzerRequest`, `SourceSnapshot` without `app/`/`ports.graph` imports; promote `manifest_fingerprint` into `model/evidence/contracts.py`).
  - Move `TreeloomAdapter` to `adapters/analyzers/treeloom.py`, narrowing raw Treeloom JSON payloads with concrete helper validators instead of `Any`.
  - Move `indexed_source_snapshot(view: GraphReader, *, project: str)`, `bind_analyzer_evidence`, `apply_analyzer_evidence`, `materialized_claim_id`, and `path_matches` into `app/evidence/analyzers.py` (resolving the `apply_evidence` collision with `app/evidence/capture.py`).
  - Migrate the five test suites (`test_reflex_treeloom.py`, `test_reflex_working_graph.py`, `test_reflex_evidence_hardening.py`, `test_reflex_newtypes.py`, `test_reflex_public_exports.py`) together and remove the flat `analyzers.py` and `treeloom_adapter.py` modules.
- **Option 2: Layer Split + Permanent Flat Compatibility Shims (`analyzers.py` & `treeloom_adapter.py`)**
  - Perform the same module split, but keep `analyzers.py` and `treeloom_adapter.py` at the flat root indefinitely re-exporting all moved symbols (including `SourceSnapshot.from_indexed_view`).
- **Option 3: Add `StaticAnalyzer` Protocol Only, Leaving `analyzers.py` and `treeloom_adapter.py` in Place**
  - Leave files at the flat root and only extract an interface protocol.
- **Option 4: Bundle `evidence` CLI Wiring + Additional Analyzer Adapters (`pycg`, `pyan3`) into This ADR**
  - Design CLI flags (`evidence capture --analyzer ...`) and additional analyzer adapters simultaneously with the layer split.

## Decision Outcome

Chosen option: **Option 1 — Full Layer Split (`ports/analyzers/` + `adapters/analyzers/` + `app/evidence/analyzers.py`) + Boundary Hardening & Clean Retirement of Flat Modules**, because it resolves the adapter-to-app reverse dependency, isolates `treeloom` strictly inside `adapters/analyzers/`, eliminates the `apply_evidence` collision in `app/evidence/`, keeps `ports/analyzers/` free of cross-port imports by lifting `indexed_source_snapshot` into `app/evidence/analyzers.py`, and avoids maintaining dead flat-root forwarding shims when zero production callers rely on them.

## Design Invariants

1. **Layer dependency firewall:**
   - `model/evidence/` imports only `model/` and stdlib.
   - `ports/analyzers/` imports only `model/evidence/` and stdlib; it never imports `ports/graph/`, `app/`, `helpers/`, `adapters/`, or `treeloom`. *Deliberate exception for filesystem reads:* unlike I/O-free `ports/scip/` and `ports/cypher/`, `SourceSnapshot.from_root()` and `SourceSnapshot.from_paths()` read local Python source bytes directly via stdlib `pathlib` because `SourceSnapshot` is the canonical manifest-capture constructor shared across analyzers and tests (abstracting local file reads behind a separate filesystem port is an explicit non-goal of this ADR).
   - `adapters/analyzers/` imports only `ports/analyzers/`, `model/evidence/`, and stdlib/provider packages (`treeloom`). `treeloom` (`CPGBuilder`, `to_json`) may be imported **only** inside `TreeloomAdapter.capture()` in `adapters/analyzers/treeloom.py`—never at module load.
   - `app/evidence/analyzers.py` imports only `ports/analyzers/`, `ports/graph/` (`GraphReader`), `model/`, `helpers/`, sibling `app/evidence/` modules, and `app/pipeline/working_graph.py` (`GraphView` explicitly allowed for materialization in `apply_analyzer_evidence`)—never `adapters/` or `treeloom`. Read-only `bind_analyzer_evidence` and `indexed_source_snapshot` continue taking `GraphReader`.
2. **Offline replay without `treeloom` installed or imported:** Importing `adapters.analyzers.treeloom.TreeloomAdapter` and calling `StaticAnalyzer.normalize(artifact, snapshot)` must succeed in a fresh Python process with `treeloom` absent/blocked (`sys.modules["treeloom"] = None`); `treeloom` is imported lazily only inside `capture()`.
3. **Manifest path validation in `SourceSnapshot.from_paths()`:** Every manifest-building path constructor—including `SourceSnapshot.from_paths()`—normalizes backslashes to POSIX separators and rejects empty, absolute, parent-traversal (`".."`), or duplicate relative paths (`ValueError`) before hashing, guaranteeing identical manifest validation across `from_root`, `indexed_source_snapshot`, and direct callers.
4. **Frozen pre-refactor digest and payload parity:** `manifest_fingerprint`, `SourceSnapshot.source_fingerprint`, `TreeloomAdapter` `artifact_id` (`_MAPPING_VERSION = "treeloom-python-v1"`), `claim_id`, `materialized_claim_id`, and `ReflexEvidence` / `EVIDENCE_ENDPOINT` payloads must match a golden fixture captured from the pre-refactor implementation byte-for-byte.
5. **No `Any` leakage across internal seams:** `SourceSnapshot`, `AnalyzerRequest`, `StaticAnalyzer`, `bind_analyzer_evidence`, `apply_analyzer_evidence`, and `path_matches` accept `object` / `Mapping[str, object]` / concrete domain types (`GraphReader`, `GraphView`, `RelPosixPath`, `PropertyValue`) at entry and narrow untrusted fields explicitly. `JsonValue` / `object` replaces `Any` on `model/evidence/contracts.py` helper parameters where callers do not require `Any` mutation.
6. **Collision-free `app/evidence` exports:** `app/evidence/capture.py` keeps `apply_evidence` for runtime trace/signature/proposal envelopes; `app/evidence/analyzers.py` exports `bind_analyzer_evidence`, `apply_analyzer_evidence`, `indexed_source_snapshot`, `materialized_claim_id`, and `path_matches` cleanly through `app/evidence/__init__.py`.
7. **Non-mutating structural contract:** `apply_analyzer_evidence` continues to emit only `ReflexEvidence` nodes and `EVIDENCE_ENDPOINT` edges (`subject`, `object`, `owner`) after revalidating base revision, `source_fingerprint`, and every matched `EndpointBinding` against `view`—never adding, deleting, or retargeting compiler-derived structural edges (`CALLS`, `IMPORTS`, etc.).

### Consequences

- **Positive:**
  - `reflex-analyzers` finishes Slice 18 cleanly: `ports/analyzers/` and `adapters/analyzers/` match `ports/scip/` + `adapters/scip/` and `ports/cypher/` + `adapters/neo4j/`.
  - Adding future static analyzers (e.g., `PyCG`, `Pyan`, or AST-based checkers) requires only a new module under `adapters/analyzers/` implementing `StaticAnalyzer` (`capture` + `normalize`), with zero changes to `model/evidence/` or `app/evidence/analyzers.py`.
  - Removing `from_indexed_view` from `SourceSnapshot` keeps `ports/analyzers/` completely independent of `ports/graph/` and `app/pipeline/working_graph.py`.
  - Resolving the `apply_evidence` name collision makes `app.evidence` imports unambiguous.
- **Negative:**
  - **Intentional Python import break and symbol renames:** Retiring flat `analyzers.py` and `treeloom_adapter.py` removes `cerberus_bench.reflex.analyzers` and `cerberus_bench.reflex.treeloom_adapter` from `test_reflex_public_exports.py`'s compatibility table, and renames `bind_evidence` -> `bind_analyzer_evidence`, `apply_evidence` -> `apply_analyzer_evidence`, `SourceSnapshot.from_indexed_view` -> `indexed_source_snapshot`, and `_path_matches` -> `path_matches`. Five test files (`test_reflex_treeloom.py`, `test_reflex_working_graph.py`, `test_reflex_evidence_hardening.py`, `test_reflex_newtypes.py`, `test_reflex_public_exports.py`) must update both their import paths (including the `CPGBuilder` monkeypatch target) and call-site symbol names.
  - Tightening `model/evidence/contracts.py` (`Any -> object` / `JsonValue`) requires careful compatibility checking with existing dict literals in tests (`test_reflex_treeloom.py`, `test_reflex_evidence_hardening.py`, `test_reflex_working_graph.py`) under Pyrefly `strict`.
- **Neutral:**
  - Wiring static analyzers into `cli/capture.py` (`reflex.evidence`) and implementing additional analyzer adapters (`pycg`, `pyan3`) remain clean follow-on decisions built atop `ports/analyzers/`.

### Confirmation

Compliance with this ADR is verified across four gates:

1. **Layer & Public Export Guards (`bench/tests/test_reflex_public_exports.py`):**
   - Every `__init__.py` under `ports/analyzers/`, `adapters/analyzers/`, and `app/evidence/` declares `__all__`.
   - Importing public facades (`model.evidence`, `ports.analyzers`, `app.evidence`) in a fresh subprocess loads neither `adapters.analyzers` nor `treeloom`.
   - Importing `cerberus_bench.reflex.adapters.analyzers.treeloom` and normalizing a saved artifact in a fresh subprocess succeeds with `treeloom` blocked (`sys.modules["treeloom"] = None`)—confirming deferred provider import in `capture()` rather than merely mocking `CPGBuilder` post-import—and calling `TreeloomAdapter().capture(request)` under that same blocked state fails with a clear `ImportError`.
   - Explicit boundary check confirms `treeloom` is imported only inside `adapters/analyzers/treeloom.py`, and zero imports of deleted `cerberus_bench.reflex.analyzers` or `cerberus_bench.reflex.treeloom_adapter` remain.
2. **Static Typing & Object-Boundary Probes (`bench/pyrefly.toml` strict + `test_reflex_static_seams.py` + `test_reflex_object_boundaries.py` + `test_reflex_newtypes.py`):**
   - `uv run --project bench --locked --dev pyrefly check --config bench/pyrefly.toml` passes with 0 errors on all touched `model/evidence/`, `ports/analyzers/`, `adapters/analyzers/`, `app/evidence/`, and test files.
   - `test_reflex_static_seams.py` confirms `TreeloomAdapter` satisfies `StaticAnalyzer` (`ports/analyzers/`) and rejects non-conforming analyzer doubles.
   - `test_reflex_object_boundaries.py` and `test_reflex_newtypes.py` pair positive controls and rejected lines for `SourceSnapshot`, `AnalyzerRequest`, `bind_analyzer_evidence` (`GraphReader`), `apply_analyzer_evidence` (`GraphView`), `indexed_source_snapshot` (`GraphReader`), and `path_matches` (requiring `RelPosixPath`, rejecting `AbsPosixPath`).
3. **Frozen Digest Parity & Behavioral Suite (`test_reflex_treeloom.py`, `test_reflex_evidence_hardening.py`, `test_reflex_working_graph.py`):**
   - Capture a golden fixture from the **pre-refactor** code (`tests/fixtures/reflex_analyzer/`) pinning `source_fingerprint`, `artifact_id`, sorted `claim.id` tuple, sorted `materialized_claim_id` tuple, and canonical `ReflexEvidence` + `EVIDENCE_ENDPOINT` subgraph; assert post-split `TreeloomAdapter.normalize()`, `bind_analyzer_evidence()`, and `apply_analyzer_evidence()` reproduce that frozen fixture byte-for-byte.
   - Verify `SourceSnapshot.from_paths()` path normalization, invalid/duplicate path rejection, and `indexed_source_snapshot()` parity via an explicit test (`test_from_paths_and_indexed_source_snapshot_preserve_include_tests_and_policy`) asserting identical file sets, `include_tests` derivation (`any(test_*.py)` when `include_tests=None`, vs. explicit override), `file_selection_policy="indexed-python-files"`, and `root_diagnostic=None`.
   - Existing endpoint binding (`matched` / `ambiguous` / `unresolved` exhaustive dispatch), `ReflexRevision` / `source_fingerprint` mismatch rejection, idempotent `apply_analyzer_evidence`, and `RelateStore` publish/reopen parity all pass.
4. **Full Scoped Suite & Documentation Hygiene:**
   - `uv run --project bench --locked --extra test python -B -m pytest -o addopts= -p no:cacheprovider -k 'reflex or scip_relate' -q` passes cleanly.
   - Regenerate generated docs (`python scripts/generate_llms_txt.py`) and verify `bench/tests/test_docs_hygiene.py` passes (covering ADR 0011 and ADR 0012).

### Proposed Solution Outline

```text
model/evidence/contracts.py
  SourceFile, SourceSpan, EndpointRef, EvidenceClaim, EvidenceBatch,
  EndpointBinding, BoundEvidence, AnalyzerArtifact,
  stable_json, stable_digest, manifest_fingerprint
        ▲
        │
ports/analyzers/analyzer.py
  SourceSnapshot (from_root, from_paths, content_for, manifest)
  AnalyzerRequest (snapshot, capabilities, producer_config, execution_budget_seconds)
  StaticAnalyzer (Protocol: analyzer: str, capture(...), normalize(...))
        ▲                                      ▲
        │                                      │
adapters/analyzers/treeloom.py         app/evidence/analyzers.py
  TreeloomAdapter                        indexed_source_snapshot(GraphReader, *, project)
  (only place importing treeloom)        bind_analyzer_evidence(GraphReader, ...)
                                         apply_analyzer_evidence(GraphView, ...)
                                         materialized_claim_id(...), path_matches(...)
```

#### Key Type & Interface Contracts (Python 3.14 / Pyrefly `strict`)

- **`model/evidence/contracts.py`:**
  - Promote `manifest_fingerprint(entries: Sequence[Mapping[str, object]]) -> str` from `app/evidence/capture.py` (with `app/evidence/capture.py` re-exporting it so existing `app.evidence` callers remain unbroken).
  - Replace `Any` in `stable_json(value: object) -> str`, `stable_digest(value: object) -> str`, and untyped `Mapping[str, Any]` fields (`raw_payload`, `coverage`, `diagnostics`, `attributes`, `measurements`) with concrete `Mapping[str, object]` / `dict[str, object]` boundaries where compatible with callers, narrowing `from_dict` inputs explicitly.
- **`ports/analyzers/analyzer.py` (`__init__.py` re-exporting via `__all__`):**
  - Preserve `_SKIP_DIRS = {".venv", "__pycache__", "_build", "data"}` alongside `SourceSnapshot.from_root()` for deterministic directory exclusion.
  - `class SourceSnapshot`:
    - `from_root(cls, root: Path, *, project: str, include_tests: bool = False, file_selection_policy: str = "root-relative-python") -> SourceSnapshot`
    - `from_paths(cls, project: str, paths: Iterable[tuple[str, Path]], *, include_tests: bool | None = None, file_selection_policy: str = "root-relative-python", root_diagnostic: str | None = None) -> SourceSnapshot`: normalizes `\` -> `/`, rejects empty, absolute, `".."`, and duplicate relative paths with `ValueError`, and derives `include_tests` from `test_*.py` filenames when `include_tests is None`. Used by `from_root`, `indexed_source_snapshot`, and direct callers under identical manifest rules.
    - `manifest` returns `tuple[SourceManifestEntry, ...]` (a `TypedDict` with `path: str`, `sha256: str`, `bytes: int`).
  - `class AnalyzerRequest`: `producer_config: Mapping[str, object] = field(default_factory=dict)`.
  - `class StaticAnalyzer(Protocol)`:
    - `analyzer: str`
    - `def capture(self, request: AnalyzerRequest) -> AnalyzerArtifact: ...`
    - `def normalize(self, artifact: AnalyzerArtifact, snapshot: SourceSnapshot) -> EvidenceBatch: ...`
- **`adapters/analyzers/treeloom.py` (`__init__.py` exporting `TreeloomAdapter`):**
  - Implements `TreeloomAdapter` conforming structurally to `StaticAnalyzer`.
  - Defers `from treeloom import CPGBuilder, to_json` into `capture()` so module import and `normalize()` run with zero `treeloom` import or availability requirement.
  - Validates/narrows parsed `treeloom.to_json(graph)` output (`Mapping[str, object]`) via small internal `_as_mapping` / `_as_list` / `_as_int` helpers instead of `Mapping[str, Any]` and untyped `dict.get`.
  - Preserves `_MAPPING_VERSION = "treeloom-python-v1"`, `artifact_id`, `claim_id`, `diagnostics`, and `measurements` verbatim.
- **`app/evidence/analyzers.py` (re-exported via `app/evidence/__init__.py`):**
  - `indexed_source_snapshot(view: GraphReader, *, project: str) -> SourceSnapshot`: reads `indexed_python_files(view)` (`app/evidence/capture.py`), requires non-empty `relative_path`, and delegates to `SourceSnapshot.from_paths(..., include_tests=None, file_selection_policy="indexed-python-files", root_diagnostic=None)` so validation runs inside `from_paths` while preserving the exact indexed file set and policy.
  - `bind_analyzer_evidence(view: GraphReader, revision: str, source: SourceSnapshot, batch: EvidenceBatch) -> BoundEvidence`: read-only over `GraphReader`; preserves `UnstampedSnapshotError` and fingerprint/revision validation plus exhaustive `EndpointBinding` resolution.
  - `apply_analyzer_evidence(view: GraphView, revision: str, bound: BoundEvidence) -> GraphView`: explicitly uses `GraphView` (`app/pipeline/working_graph.py`) for `apply()`; preserves revalidation of `base_revision`, `source_fingerprint`, and matched bindings, plus exhaustive `match` + `assert_never` over `EndpointBinding.status` and deterministic `ReflexEvidence` / `EVIDENCE_ENDPOINT` emission.
  - `path_matches(props: Mapping[str, object], relative_path: RelPosixPath) -> bool` (with `RelPosixPath` enforced for `test_reflex_newtypes.py` boundary checks).

## Pros and Cons of the Options

### Option 1: Full Layer Split + Boundary Hardening & Flat Retirement (Selected)

- **Good**, because it finishes Slice 18 cleanly and enforces every `DESIGN.md` layer boundary (`ports/analyzers/` -> `model/evidence/` only, `treeloom` confined to `adapters/analyzers/treeloom.py`).
- **Good**, because `StaticAnalyzer` provides an immediate GoF extension seam for additional static analyzers without altering `app/evidence/`.
- **Good**, because separating `apply_analyzer_evidence` from `app/evidence/capture.apply_evidence` removes an active naming collision.
- **Neutral**, because `from_indexed_view` moves from a `SourceSnapshot` classmethod into `app/evidence/analyzers.indexed_source_snapshot`, requiring a one-line update in `test_reflex_treeloom.py`.
- **Bad**, because retiring flat `analyzers.py` and `treeloom_adapter.py` requires updating imports across five test files (including the `CPGBuilder` monkeypatch target).

### Option 2: Layer Split + Permanent Flat Compatibility Shims

- **Good**, because existing test imports work temporarily without edits.
- **Bad**, because zero production callers use the flat modules, leaving `treeloom_adapter.py` importing `adapters` at the flat root and prolonging the `apply_evidence` / `SourceSnapshot.from_indexed_view` boundary leak.

### Option 3: `StaticAnalyzer` Protocol Only

- **Good**, because minimal files move.
- **Bad**, because `treeloom` remains imported outside `adapters/`, `TreeloomAdapter` still transitively pulls in `app/`, and Slice 18 remains incomplete.

### Option 4: Bundle `evidence` CLI Wiring + Additional Analyzers

- **Good**, because end-to-end CLI usage would land in one push.
- **Bad**, because mixing CLI UX/flag design and new analyzer projection schemas (`pycg`/`pyan3`) into the structural boundary refactor violates single-decision ADR scope and delays landing the clean seam.

## More Information

- **Official references consulted:**
  - [Python Typing Specification](https://typing.python.org/en/latest/spec/)
- **Repository artifacts:**
  - [Reflex DESIGN.md](../../bench/cerberus_bench/reflex/DESIGN.md) (Slice 16, Slice 18, Slice 28, Public Python exports)
  - [Bench Pyrefly Config](../../bench/pyrefly.toml)
  - [Existing Treeloom Tests](../../bench/tests/test_reflex_treeloom.py)
  - [Existing Evidence Hardening Tests](../../bench/tests/test_reflex_evidence_hardening.py)
- **Follow-on planning:** Once Sol approves this ADR, write a detailed task-by-task implementation plan under `docs/superpowers/plans/` before SWE-agent executes; CLI integration (`evidence capture --analyzer ...`) and additional analyzer adapters (`pycg`, `pyan3`) will be scoped as separate follow-on ADRs/specs.
