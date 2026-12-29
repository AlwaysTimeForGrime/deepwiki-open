"""Public Python exports and documented ``python -m`` entry points."""

from __future__ import annotations

import ast
import importlib
import subprocess
import sys
from pathlib import Path

import pytest

PROJECT = Path(__file__).resolve().parents[1]
REFLEX = PROJECT / "reflex"


PACKAGE_EXPORTS = {
    "reflex.model.graph": {
        "DeleteEdges",
        "DeleteNode",
        "Edge",
        "EdgeKey",
        "GraphRevision",
        "GraphSlice",
        "GraphRecordsSource",
        "GraphSnapshot",
        "Node",
        "NodeKey",
        "Normalized",
        "Op",
        "RemoveProp",
        "SetProp",
        "SnapshotRef",
        "SnapshotTarget",
        "UpsertEdge",
        "UpsertNode",
        "canonical_rows",
        "external_key",
        "file_key",
        "incoming",
        "neighbors",
        "node_key_of",
        "node_labels",
        "normalize_view",
        "outgoing",
        "portable_normalized_view",
        "prop",
        "repo_key",
        "revision_from_nodes",
        "subgraph",
        "symbol_key",
    },
    "reflex.model.pipeline": {
        "StageContext",
        "StageManifest",
        "StageResult",
        "WriteClaim",
        "parallel_manifest",
        "rollup",
        "rollup_manifest",
        "rollup_manifests",
        "sequence_manifest",
        "validate_metadata_owners",
    },
    "reflex.model.retrieval": {"IndexMetadata", "SearchHit"},
    "reflex.model.scip": {
        "DEFINITION_SYMBOL_ROLE",
        "UNSPECIFIED_POSITION_ENCODING",
        "UTF8_CODE_UNIT_OFFSET_FROM_LINE_START",
        "UTF16_CODE_UNIT_OFFSET_FROM_LINE_START",
        "UTF32_CODE_UNIT_OFFSET_FROM_LINE_START",
        "ScipDocument",
        "ScipIndex",
        "ScipMetadata",
        "ScipOccurrence",
        "ScipRelationship",
        "ScipSymbolInfo",
    },
    "reflex.ports.cypher": {
        "CALL_SUBQUERY",
        "CAPABILITY_NAMES",
        "CYPHER5",
        "CYPHER25",
        "KNOWN_DIALECTS",
        "ROLLBACK",
        "UNWIND_BATCHING",
        "CapabilityMismatchError",
        "CypherCapabilities",
        "CypherDriver",
        "CypherDriverError",
        "CypherRecord",
        "CypherResult",
        "CypherTx",
        "DialectMismatchError",
        "Executor",
        "GraphDriver",
        "GraphSession",
        "QuerySession",
        "TransactionRunner",
        "UnsupportedProviderError",
    },
    "reflex.model.evidence": {
        "AnalyzerArtifact",
        "BoundEvidence",
        "EndpointBinding",
        "EndpointBindingStatus",
        "EndpointRef",
        "EvidenceBatch",
        "EvidenceClaim",
        "SourceFile",
        "SourceSpan",
        "manifest_fingerprint",
        "stable_digest",
        "stable_json",
    },
    "reflex.cypher": {
        "CompiledStatement",
        "OpBatchReport",
        "OpBatchVerificationError",
        "compile_ops",
        "compile_snapshot",
        "execute_ops",
        "safe_cypher_ident",
    },
    "reflex.ports.graph": {
        "GraphReader",
        "GraphStore",
        "GraphStoreError",
        "SnapshotUnavailableError",
        "StaleSnapshotError",
        "UnstampedSnapshotError",
    },
    "reflex.ports.analyzers": {
        "AnalyzerRequest",
        "SourceManifestEntry",
        "SourceSnapshot",
        "StaticAnalyzer",
    },
    "reflex.ports.evaluation": {
        "AccessMode",
        "EngineName",
        "ProbeOperation",
        "QueryOutcome",
        "QueryStatus",
        "ReadQueryFamily",
        "SnapshotArchiver",
        "UnsupportedEngineError",
        "Workspace",
        "WorkspaceDiagnostic",
        "WorkspaceFactory",
        "WorkspaceSeedError",
        "normalize_engine",
        "normalize_probe_operation",
        "validate_access",
    },
    "reflex.ports.lsp": {"LspClient", "LspConnector"},
    "reflex.ports.pipeline": {"GraphReadProtocol", "Stage"},
    "reflex.ports.retrieval": {"Embedder", "Reranker"},
    "reflex.ports.runtime": {"RuntimeCapture", "RuntimeProbe"},
    "reflex.ports.scip": {"ScipDecoder", "ScipGenerator"},
    "reflex.adapters.analyzers": {"TreeloomAdapter"},
    "reflex.adapters.evaluation": {
        "DefaultWorkspaceFactory",
        "OcgWorkspace",
        "RelateSnapshotArchiver",
        "RelateWorkspace",
    },
    "reflex.adapters.neo4j": {
        "Neo4jDriver", "Neo4jGraphDriver", "Neo4jRecord", "Neo4jResult",
        "Neo4jSession", "Neo4jTx", "connect_neo4j", "read_snapshot",
    },
    "reflex.adapters.relate": {
        "RelateDriver",
        "RelateRecord",
        "RelateResult",
        "RelateStore",
        "RelateTx",
    },
    "reflex.adapters.retrieval": {
        "LiveEmbeddingProvider",
        "LiveReranker",
        "build_embedding_provider",
    },
    "reflex.adapters.runtime": {
        "RuntimeCaptureAdapter",
        "RuntimeProbeAdapter",
        "capture_trace",
        "resolve_signatures",
        "worker_resolve",
    },
    "reflex.adapters.scip": {
        "PyreflyScipDecoder",
        "PyreflyScipGenerator",
        "decode_bytes",
        "decode_index_file",
        "pyrefly_binary",
    },
    "reflex.app.evaluation": {
        "CHILD_MODULE",
        "ComparisonInputs",
        "ComparisonReport",
        "CoverageReport",
        "EDGE_LOOKUP_FAMILY",
        "EngineReadReport",
        "EngineWriteReport",
        "ManifestRow",
        "MemoryProbeReport",
        "ReadParityReport",
        "ReadProbeRequest",
        "RebuildSideSummary",
        "WriteProbeRequest",
        "WriteSegmentReport",
        "canonical_rows",
        "compare_rebuilds",
        "coverage_report",
        "edge_lookup_probe",
        "evaluate_read_parity",
        "evaluate_write_segment",
        "measure_isolated",
        "pinned_comparison_inputs",
        "portable_normalized_view",
        "process_peak_rss_bytes",
        "reflex_read_query_families",
        "run_probe_child",
        "source_manifest",
    },
    "reflex.app.evidence": {
        "PROPOSAL_ENDPOINT_LABELS",
        "apply_analyzer_evidence",
        "apply_evidence",
        "apply_proposal",
        "apply_signatures",
        "apply_trace",
        "audit_arity",
        "bind_analyzer_evidence",
        "capture",
        "capture_artifact",
        "evidence_record",
        "indexed_python_files",
        "indexed_source_snapshot",
        "manifest_fingerprint",
        "materialized_claim_id",
        "path_matches",
        "require_revision",
        "require_stamped",
        "revision_of",
        "source_fingerprint",
        "source_fingerprints",
        "validate_proposal_artifact",
        "validate_signatures_artifact",
        "validate_trace_artifact",
        "working_copy",
    },
    "reflex.app.exploration": {
        "SymbolCandidate",
        "SymbolLookup",
        "TraversalEdge",
        "TraversalResult",
        "find_symbols",
        "lookup_symbols",
        "traverse",
    },
    "reflex.app.pipeline.stages": {
        "DeriveCallShapes",
        "DeriveChunks",
        "DeriveContext",
        "DeriveCpg",
        "DeriveExternalScip",
        "DeriveReferences",
        "DeriveSpans",
        "DeriveStructure",
        "DeriveStubResolve",
        "DeriveVerify",
        "EnrichInheritance",
        "ExtractParams",
        "InferCallEdges",
        "ResolveExternalCalls",
        "ResolveImports",
        "default_stages",
    },
    "reflex.app.retrieval": {
        "attach_embeddings",
        "index_metadata",
        "search",
    },
}

COMPATIBILITY_EXPORTS = {
    "reflex.evidence": {"main"},
    "reflex.retrieval": {"main"},
    "reflex.inspect": {"main"},
    "reflex.pipeline": {
        "main",
        "rebuild",
        "stamp_revision",
    },
    "reflex.build": {"main"},
}

SUPPORTED_IMPORTS = {
    "reflex.helpers.lsp": {
        "RecordingLsp",
        "ScriptedLsp",
    },
    "reflex.adapters.relate.publish": {
        "Normalized",
        "normalize_db",
        "normalize_view",
        "portable_normalized_view",
        "publish_view",
        "read_view",
        "write_view",
    },
    "reflex.adapters.scip.decode": {
        "PyreflyScipDecoder",
        "decode_bytes",
        "decode_index_file",
        "validate_index",
    },
    "reflex.helpers.paths": {"BENCH", "PACKAGE", "REFLEX", "REPO", "module_of"},
    "reflex.adapters.analyzers.treeloom": {"TreeloomAdapter"},
    "reflex.adapters.neo4j.driver": {"Neo4jDriver"},
    "reflex.adapters.neo4j.record": {"Neo4jRecord"},
    "reflex.adapters.neo4j.result": {"Neo4jResult"},
    "reflex.adapters.neo4j.snapshot": {"read_snapshot", "snapshot_reader"},
    "reflex.adapters.neo4j.tx": {"Neo4jTx"},
    "reflex.adapters.neo4j.session": {
        "Neo4jGraphDriver", "Neo4jSession", "connect_neo4j",
    },
    "reflex.adapters.relate.driver": {"RelateDriver"},
    "reflex.adapters.relate.record": {"RelateRecord"},
    "reflex.adapters.relate.store": {
        "RelateStore",
        "reference_for_path",
    },
    "reflex.adapters.scip.decode": {
        "PyreflyScipDecoder",
        "decode_bytes",
        "decode_index_file",
    },
    "reflex.app.evidence.analyzers": {
        "apply_analyzer_evidence",
        "bind_analyzer_evidence",
        "indexed_source_snapshot",
        "materialized_claim_id",
        "path_matches",
    },
    "reflex.app.exploration.symbols": {
        "SymbolCandidate",
        "SymbolLookup",
        "find_symbols",
        "lookup_symbols",
    },
    "reflex.app.exploration.traversal": {
        "TraversalEdge",
        "TraversalResult",
        "traverse",
    },
    "reflex.app.pipeline.runner": {
        "run_parallel",
        "run_sequential",
    },
    "reflex.app.pipeline.seed": {"seed_view"},
    "reflex.app.pipeline.working_graph": {"GraphView"},
    "reflex.app.evidence.signatures": {"classify"},
    "reflex.helpers.calls": {"call_sites", "enclosing"},
    "reflex.helpers.callshape": {"shape_rows"},
    "reflex.helpers.chunks": {"score_coverage", "union_lines"},
    "reflex.helpers.indexcheck": {"require_consistent"},
    "reflex.helpers.params": {"method_flags", "positional_params"},
    "reflex.helpers.positions": {"callee_token_pos"},
    "reflex.ports.cypher.capabilities": {
        "CALL_SUBQUERY",
        "CAPABILITY_NAMES",
        "ROLLBACK",
        "UNWIND_BATCHING",
        "CypherCapabilities",
    },
    "reflex.ports.cypher.dialect": {
        "CYPHER5",
        "CYPHER25",
        "KNOWN_DIALECTS",
    },
    "reflex.ports.cypher.driver": {"CypherDriver"},
    "reflex.ports.cypher.errors": {
        "CapabilityMismatchError",
        "CypherDriverError",
        "DialectMismatchError",
        "UnsupportedProviderError",
    },
    "reflex.ports.cypher.executor": {"Executor", "TransactionRunner"},
    "reflex.ports.cypher.record": {"CypherRecord"},
    "reflex.ports.cypher.session": {
        "GraphDriver",
        "GraphSession",
        "QuerySession",
    },
    "reflex.ports.lsp.client": {"LspClient", "LspConnector"},
    "reflex.model.evidence.contracts": {
        "AnalyzerArtifact",
        "BoundEvidence",
        "EndpointBinding",
        "EndpointBindingStatus",
        "EndpointRef",
        "EvidenceBatch",
        "EvidenceClaim",
        "SourceFile",
        "SourceSpan",
        "manifest_fingerprint",
        "stable_digest",
        "stable_json",
    },
    "reflex.cypher.batch": {
        "OpBatchReport",
        "OpBatchVerificationError",
        "execute_ops",
    },
    "reflex.cypher.compiler": {
        "CompiledStatement",
        "compile_ops",
        "compile_snapshot",
    },
    "reflex.cypher.cypher25": {
        "emit_ops_cypher25",
        "emit_snapshot_cypher25",
    },
    "reflex.cypher.idents": {"CypherIdent", "safe_cypher_ident"},
    "reflex.cypher.statement": {
        "CompiledCheck",
        "CompiledStatement",
        "EdgeIdentityCheck",
        "SnapshotVerify",
    },
    "reflex.adapters.relate.session": {
        "RelateGraphDriver",
        "RelateSession",
        "connect_relate",
    },
    "reflex.helpers.structure": {"class_literal", "subclass_registry"},
}


def _assert_declared_exports(module_name: str, expected: set[str]) -> None:
    module = importlib.import_module(module_name)
    declared = getattr(module, "__all__", None)
    assert declared is not None, f"{module_name} does not declare __all__"
    assert len(declared) == len(set(declared)), f"duplicate __all__ in {module_name}"
    assert set(declared) == expected, f"{module_name}: {sorted(set(declared) ^ expected)}"
    for name in declared:
        assert not name.startswith("_"), f"private name {name!r} in {module_name}.__all__"
        assert hasattr(module, name), f"{module_name}.{name} is missing"
    local_ns: dict[str, object] = {}
    exec(f"from {module_name} import *", {}, local_ns)
    assert set(local_ns) == expected


@pytest.mark.parametrize(
    ("module_name", "expected"), sorted(PACKAGE_EXPORTS.items())
)
def test_package_facades_declare_intentional_exports(
    module_name: str, expected: set[str]
) -> None:
    _assert_declared_exports(module_name, expected)


@pytest.mark.parametrize(
    ("module_name", "expected"), sorted(COMPATIBILITY_EXPORTS.items())
)
def test_compatibility_modules_list_supported_python_names(
    module_name: str, expected: set[str]
) -> None:
    _assert_declared_exports(module_name, expected)


@pytest.mark.parametrize(("module_name", "names"), sorted(SUPPORTED_IMPORTS.items()))
def test_supported_repository_import_paths(module_name: str, names: set[str]) -> None:
    module = importlib.import_module(module_name)
    for name in names:
        assert hasattr(module, name), f"{module_name}.{name} is missing"


def test_neo4j_imports_stay_in_adapter_and_legacy_modules() -> None:
    legacy: set[str] = set()
    unexpected = []
    for path in REFLEX.rglob("*.py"):
        relative = path.relative_to(REFLEX)
        if relative.parts[:2] == ("adapters", "neo4j"):
            continue
        if len(relative.parts) == 1 and relative.stem in legacy:
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                modules = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0:
                modules = [node.module or ""]
            else:
                continue
            if any(module.split(".")[0] == "neo4j" for module in modules):
                unexpected.append((relative.as_posix(), node.lineno))
    assert not unexpected


def test_treeloom_imports_stay_in_analyzer_adapter_and_flat_modules_retired() -> None:
    unexpected = []
    for path in REFLEX.rglob("*.py"):
        relative = path.relative_to(REFLEX)
        if relative.as_posix() == "adapters/analyzers/treeloom.py":
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                modules = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0:
                modules = [node.module or ""]
            else:
                continue
            if any(module.split(".")[0] == "treeloom" for module in modules):
                unexpected.append((relative.as_posix(), node.lineno))
    assert not unexpected
    assert not (REFLEX / "analyzers.py").exists()
    assert not (REFLEX / "treeloom_adapter.py").exists()
    assert not (REFLEX / "pilot.py").exists()
    assert not (REFLEX / "runtime_probe.py").exists()
    assert not (REFLEX / "_runtime_worker.py").exists()
    assert not (REFLEX / "_tracer.py").exists()
    assert not (REFLEX / "workspace.py").exists()
    assert not (REFLEX / "workspace_write.py").exists()
    assert not (REFLEX / "memory_probe.py").exists()
    assert not (REFLEX / "comparison.py").exists()
    allowed_root = {
        "__init__",
        "build",
        "evidence",
        "inspect",
        "layout",
        "pipeline",
        "retrieval",
        "scip_relate",
        "service",
    }
    stray = sorted(
        path.name for path in REFLEX.glob("*.py") if path.stem not in allowed_root
    )
    assert not stray, f"retired/unmigrated flat-root modules found: {stray}"


def test_every_package_initializer_declares_exports() -> None:
    missing = []
    for path in sorted(REFLEX.rglob("__init__.py")):
        if "__pycache__" in path.parts:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8-sig"))
        if not any(
            isinstance(node, (ast.Assign, ast.AnnAssign))
            and any(
                isinstance(target, ast.Name) and target.id == "__all__"
                for target in (
                    node.targets if isinstance(node, ast.Assign) else [node.target]
                )
            )
            for node in tree.body
        ):
            missing.append(str(path.relative_to(REFLEX)))
    assert not missing


def test_app_ports_and_model_initializers_do_not_import_adapters_or_providers() -> None:
    forbidden = (
        "reflex.adapters",
        "cerberus_bench.providers",
        "relate",
        "neo4j",
    )
    offenders = []
    for layer in ("model", "ports", "app"):
        for path in sorted((REFLEX / layer).rglob("__init__.py")):
            if "__pycache__" in path.parts:
                continue
            tree = ast.parse(path.read_text(encoding="utf-8-sig"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    modules = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom) and node.module:
                    modules = [node.module]
                else:
                    continue
                for module in modules:
                    if any(
                        module == prefix or module.startswith(prefix + ".")
                        for prefix in forbidden
                    ):
                        offenders.append((path.relative_to(REFLEX).as_posix(), module))
    assert not offenders


def test_importing_public_facades_does_not_load_providers() -> None:
    facade_names = [
        "reflex.model.graph",
        "reflex.model.pipeline",
        "reflex.model.scip",
        "reflex.model.evidence",
        "reflex.cypher",
        "reflex.ports.graph",
        "reflex.ports.cypher",
        "reflex.ports.lsp",
        "reflex.ports.analyzers",
        "reflex.ports.evaluation",
        "reflex.app.evaluation",
        "reflex.app.evidence",
        "reflex.app.exploration",
        "reflex.app.pipeline",
        "reflex.app.pipeline.stages",
        "reflex.app.retrieval",
    ]
    script = (
        "import importlib, sys; "
        f"[importlib.import_module(name) for name in {facade_names!r}]; "
        "forbidden = sorted("
        "name for name in sys.modules "
        "if name.startswith('reflex.adapters') "
        "or name.startswith('cerberus_bench.providers') "
        "or name in {'relate', 'neo4j', 'treeloom', 'ocg'}"
        "); "
        "print(forbidden)"
    )
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=PROJECT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "[]"


@pytest.mark.parametrize(
    ("module", "top_options", "subcommand_options"),
    [
        (
            "reflex.build",
            ("--root", "--target", "--parallel", "--measure"),
            None,
        ),
        (
            "reflex.inspect",
            (
                "--base",
                "--label",
                "--external",
                "--depth",
                "--direction",
                "--type",
            ),
            None,
        ),
        (
            "reflex.evidence",
            (),
            (
                ("capture", ("--base", "--out", "--python", "--signatures")),
                ("apply", ("--base", "--target", "--trace", "--proposal")),
            ),
        ),
        (
            "reflex.retrieval",
            (),
            (
                ("index", ("--base", "--target", "--provider", "--model", "--dimensions")),
                ("query", ("--base", "--top-k", "--rerank", "query")),
            ),
        ),
    ],
)
def test_documented_module_commands_forward_arguments_and_exit_status(
    module: str,
    top_options: tuple[str, ...],
    subcommand_options: tuple[tuple[str, tuple[str, ...]], ...] | None,
) -> None:
    helped = subprocess.run(
        [sys.executable, "-m", module, "--help"],
        cwd=PROJECT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert helped.returncode == 0, helped.stderr
    for option in top_options:
        assert option in helped.stdout
    for subcommand, options in subcommand_options or ():
        assert subcommand in helped.stdout
        sub_help = subprocess.run(
            [sys.executable, "-m", module, subcommand, "--help"],
            cwd=PROJECT,
            capture_output=True,
            text=True,
            check=False,
        )
        assert sub_help.returncode == 0, sub_help.stderr
        for option in options:
            assert option in sub_help.stdout

    invalid = subprocess.run(
        [sys.executable, "-m", module, "--not-a-real-option"],
        cwd=PROJECT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert invalid.returncode == 2, invalid.stdout + invalid.stderr


def test_python_forwarders_expose_the_cli_main_functions() -> None:
    from reflex import evidence, inspect, retrieval
    from reflex.cli import capture as capture_cli
    from reflex.cli import inspect as inspect_cli
    from reflex.cli import retrieve as retrieval_cli

    assert evidence.main is capture_cli.main
    assert retrieval.main is retrieval_cli.main
    assert inspect.main is inspect_cli.main
