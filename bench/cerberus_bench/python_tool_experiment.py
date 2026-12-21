"""Source-grounded helpers for the opt-in Python tool comparison.

Coordinates in manifests are one-based Unicode code-point positions, with an
exclusive end. Gold and query inputs are kept separate throughout.
"""

from __future__ import annotations

import ast
import hashlib
import json
import os
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path
from typing import Any

from .tool_experiment import Evidence, _source_verify


class InvalidGold(ValueError):
    """The reviewed source and its manifest no longer agree."""


def canonical_digest(value: Any) -> str:
    encoded = json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def file_digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _source_path(root: Path, name: str, *, directory: bool = False) -> Path:
    relative = Path(name.replace("\\", "/"))
    if relative.is_absolute() or not relative.parts or ".." in relative.parts:
        raise InvalidGold(f"invalid source path: {name!r}")
    root = root.resolve()
    path = (root / relative).resolve()
    valid = path.is_dir() if directory else path.is_file()
    if not path.is_relative_to(root) or not valid:
        raise InvalidGold(f"source path is missing or outside root: {name!r}")
    return path


def _case_root(fixture: Path, name: str) -> Path:
    relative = Path(name.replace("\\", "/"))
    if relative.is_absolute() or not relative.parts or ".." in relative.parts:
        raise InvalidGold(f"invalid case root: {name!r}")
    root = fixture.resolve()
    path = (root / relative).resolve()
    if not path.is_relative_to(root) or not path.is_dir():
        raise InvalidGold(f"case root is missing or outside fixture: {name!r}")
    return path


def source_manifest(root: Path) -> dict[str, str]:
    """Hash source inputs, excluding manifests, tool state and generated files."""
    ignored = {
        ".venv",
        ".git",
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        ".pyrefly",
        ".repowise",
        ".codemap",
    }
    files: dict[str, str] = {}
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root)
        if any(part in ignored for part in rel.parts) or not path.is_file():
            continue
        if path.suffix in {".py", ".pyi"} or rel.as_posix() in {
            "pyproject.toml",
            "uv.lock",
        }:
            if not path.resolve().is_relative_to(root.resolve()):
                raise InvalidGold(f"source symlink escapes root: {rel}")
            files[rel.as_posix()] = file_digest(path)
    return files


def _position(anchor: dict[str, Any], prefix: str = "") -> tuple[int, int]:
    line = anchor.get(prefix + "line")
    column = anchor.get(prefix + "column", 1)
    if not isinstance(line, int) or isinstance(line, bool) or line < 1:
        raise InvalidGold(f"invalid line in anchor: {anchor!r}")
    if not isinstance(column, int) or isinstance(column, bool) or column < 1:
        raise InvalidGold(f"invalid column in anchor: {anchor!r}")
    return line, column


def validate_anchor(
    root: Path, anchor: dict[str, Any], *, require_text: bool = True
) -> None:
    """Validate an exact one-based source range and its independently reviewed text."""
    if not isinstance(anchor, dict) or not isinstance(anchor.get("path"), str):
        raise InvalidGold(f"invalid source anchor: {anchor!r}")
    path = _source_path(root, anchor["path"])
    line, column = _position(anchor)
    if "end_line" not in anchor or "end_column" not in anchor:
        raise InvalidGold(f"source anchor requires an exact end range: {anchor!r}")
    end_line = anchor["end_line"]
    end_column = anchor["end_column"]
    try:
        lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    except (OSError, UnicodeError) as exc:
        raise InvalidGold(f"cannot read {path}: {exc}") from exc
    if line > len(lines) or column > len(lines[line - 1].rstrip("\r\n")) + 1:
        raise InvalidGold(f"anchor outside source: {anchor!r}")
    if (
        not isinstance(end_line, int)
        or isinstance(end_line, bool)
        or end_line < line
        or end_line > len(lines)
        or not isinstance(end_column, int)
        or isinstance(end_column, bool)
        or end_column < 1
        or end_column > len(lines[end_line - 1].rstrip("\r\n")) + 1
        or (end_line == line and end_column < column)
    ):
        raise InvalidGold(f"invalid end range: {anchor!r}")
    text = anchor.get("text")
    if require_text and (not isinstance(text, str) or not text):
        raise InvalidGold(f"source anchor requires exact text: {anchor!r}")
    if text is not None:
        selected = lines[line - 1 : end_line]
        selected[0] = selected[0][column - 1 :]
        if len(selected) == 1:
            selected[0] = selected[0][: end_column - column]
        else:
            selected[-1] = selected[-1][: end_column - 1]
        if "".join(selected) != text:
            raise InvalidGold(f"source text mismatch: {anchor!r}")
    evidence = _source_verify(
        Evidence(path=anchor["path"], start_line=line, end_line=end_line),
        root.resolve(),
    )
    if not evidence.verified:
        raise InvalidGold(f"unverifiable anchor: {anchor!r}")


def validate_definition(
    root: Path, anchor: dict[str, Any], symbol: str | None = None
) -> None:
    validate_anchor(root, anchor, require_text=False)
    path = _source_path(root, anchor["path"])
    try:
        source = path.read_text(encoding="utf-8")
        # pyrefly: ignore[internal-error, missing-attribute]
        tree = ast.parse(source, filename=str(path))
    except (SyntaxError, UnicodeError) as exc:
        raise InvalidGold(f"invalid Python source {path}: {exc}") from exc
    line, column = _position(anchor)
    candidates = [
        node
        # pyrefly: ignore[missing-attribute]
        for node in ast.walk(tree)
        # pyrefly: ignore[internal-error, missing-attribute]
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
        and node.lineno == line
    ]
    if symbol:
        candidates = [
            node for node in candidates if node.name == symbol.rsplit(".", 1)[-1]
        ]
    if not candidates:
        raise InvalidGold(
            f"definition does not identify a Python definition: {anchor!r}"
        )
    source_line = source.splitlines()[line - 1]
    node = candidates[0]
    # pyrefly: ignore[missing-attribute]
    keyword = "class" if isinstance(node, ast.ClassDef) else "def"
    name_offset = source_line.find(node.name, source_line.find(keyword) + len(keyword))
    if name_offset < 0 or column != name_offset + 1:
        raise InvalidGold(
            f"definition column must identify the symbol name: {anchor!r}"
        )
    if (
        anchor["end_line"] != line
        or anchor["end_column"] != name_offset + len(node.name) + 1
    ):
        raise InvalidGold(
            f"definition range must cover only the symbol name: {anchor!r}"
        )


def _ast_column(line: str, byte_offset: int) -> int:
    try:
        return len(line.encode("utf-8")[:byte_offset].decode("utf-8")) + 1
    except UnicodeDecodeError as exc:
        raise InvalidGold("AST column falls inside a UTF-8 code point") from exc


def validate_query(root: Path, query: dict[str, Any]) -> None:
    if not isinstance(query.get("id"), str) or not isinstance(query.get("symbol"), str):
        raise InvalidGold("query must contain id and symbol strings")
    validate_definition(root, query.get("definition", {}), query["symbol"])
    gold = query.get("gold")
    if not isinstance(gold, dict):
        raise InvalidGold("query must contain a gold object")
    if "references_complete" in gold and not isinstance(
        gold["references_complete"], bool
    ):
        raise InvalidGold("gold.references_complete must be boolean")
    if "edges_complete" in gold and not isinstance(gold["edges_complete"], bool):
        raise InvalidGold("gold.edges_complete must be boolean")
    for field in (
        "references",
        "edges",
        "inferred_edges",
        "type_only_relations",
        "property_relations",
        "decorator_relations",
        "source_visible_invocations",
        "negative_controls",
    ):
        if field in gold and not isinstance(gold[field], list):
            raise InvalidGold(f"gold.{field} must be a list")
    for reference in gold.get("references", []):
        validate_anchor(root, reference)
    inferred_classes = {
        "callable_instance_dispatch",
        "partial_underlying_dispatch",
        "dynamic_literal_getattr",
    }
    for edge in gold.get("inferred_edges", []):
        if (
            not isinstance(edge, dict)
            or edge.get("classification") not in inferred_classes
        ):
            raise InvalidGold(f"unknown inferred edge classification: {edge!r}")
    for edge in [*gold.get("edges", []), *gold.get("inferred_edges", [])]:
        if not isinstance(edge, dict) or not all(
            key in edge for key in ("caller", "callee", "site")
        ):
            raise InvalidGold(f"incomplete gold edge: {edge!r}")
        validate_definition(root, edge["caller"])
        validate_definition(root, edge["callee"])
        validate_anchor(root, edge["site"])
        site = edge["site"]
        # pyrefly: ignore[missing-attribute]
        tree = ast.parse(_source_path(root, site["path"]).read_text(encoding="utf-8"))
        source_lines = (
            _source_path(root, site["path"]).read_text(encoding="utf-8").splitlines()
        )
        site_start = (site["line"], site["column"])
        site_end = (site["end_line"], site["end_column"])
        if not any(
            # pyrefly: ignore[missing-attribute]
            isinstance(node, ast.Call)
            and (
                node.lineno,
                _ast_column(source_lines[node.lineno - 1], node.col_offset),
            )
            == site_start
            and (
                node.end_lineno,
                _ast_column(source_lines[node.end_lineno - 1], node.end_col_offset),
            )
            == site_end
            # pyrefly: ignore[missing-attribute]
            for node in ast.walk(tree)
        ):
            raise InvalidGold(
                f"edge site range does not identify a complete call expression: {site!r}"
            )


def validate_manifest(root: Path, manifest: dict[str, Any]) -> dict[str, str]:
    if not isinstance(manifest, dict) or not isinstance(manifest.get("queries"), list):
        raise InvalidGold("manifest must contain a queries list")
    files = source_manifest(root)
    expected = manifest.get("source_digest")
    if expected is not None and expected != canonical_digest(files):
        raise InvalidGold("source digest mismatch")
    seen: set[str] = set()
    for query in manifest["queries"]:
        if not isinstance(query, dict):
            raise InvalidGold("query must be an object")
        validate_query(root, query)
        if query["id"] in seen:
            raise InvalidGold(f"duplicate query id: {query['id']}")
        seen.add(query["id"])
    return files


def _anchor_key(anchor: dict[str, Any]) -> tuple[Any, ...]:
    # Missing range endpoints are not inferred: callers must provide complete
    # native ranges to claim exact complete-edge matches.
    if not all(
        key in anchor for key in ("path", "line", "column", "end_line", "end_column")
    ):
        raise ValueError("anchor lacks a complete range")
    return (
        anchor["path"].replace("\\", "/"),
        anchor["line"],
        anchor["column"],
        anchor["end_line"],
        anchor["end_column"],
    )


def edge_key(edge: dict[str, Any]) -> tuple[Any, ...]:
    return tuple(_anchor_key(edge[part]) for part in ("caller", "callee", "site"))


def score_edges(gold: list[dict[str, Any]], result: dict[str, Any]) -> dict[str, Any]:
    """Score only complete native call edges, never partial or unavailable data."""
    if result.get("edge_kind") != "native-complete":
        return {
            "status": "unsupported",
            "score": None,
            "reason": "operation does not report native complete call edges",
        }
    status = result.get("status", "unknown")
    if status != "available" or result.get("complete") is not True:
        return {
            "status": status if status != "available" else "incomplete",
            "score": None,
        }
    try:
        expected = {edge_key(edge) for edge in gold}
        actual = {edge_key(edge) for edge in result.get("edges", [])}
    except (KeyError, TypeError, ValueError) as exc:
        return {"status": "ambiguous", "score": None, "error": str(exc)}
    # Gold enumerates calls *to* the queried definition. A native call-hierarchy
    # response also reports calls *from* it; those are not false positives.
    definitions = {key[1] for key in expected}
    if len(definitions) == 1:
        definition = next(iter(definitions))
        actual = {
            key for key in actual if not (key[0] == definition and key[1] != definition)
        }
    return {
        "status": "scored",
        "score": {
            "tp": len(expected & actual),
            "fp": len(actual - expected),
            "fn": len(expected - actual),
        },
    }


def score_references(
    gold: list[dict[str, Any]], result: dict[str, Any], *, gold_complete: bool = False
) -> dict[str, Any]:
    """Score comprehensive exact symbol occurrence ranges separately from edges."""
    if result.get("provenance", {}).get("kind") == "syntax":
        return {
            "status": "unsupported",
            "score": None,
            "reason": "syntax candidates are not resolved references",
        }
    if result.get("status") != "available":
        return {"status": result.get("status", "unknown"), "score": None}
    if not gold_complete:
        return {
            "status": "gold-incomplete",
            "score": None,
            "reason": "reviewed anchors are not a comprehensive reference set",
        }
    if result.get("complete") is not True:
        return {"status": "incomplete", "score": None}
    try:
        expected = {_anchor_key(anchor) for anchor in gold}
        actual = {_anchor_key(anchor) for anchor in result.get("references", [])}
    except (KeyError, TypeError, ValueError) as exc:
        return {"status": "unsupported", "score": None, "reason": str(exc)}
    return {
        "status": "scored",
        "score": {
            "tp": len(expected & actual),
            "fp": len(actual - expected),
            "fn": len(expected - actual),
        },
    }


def _edge_categories(gold: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    edges = gold.get("edges", [])
    unconditional = [
        edge for edge in edges if edge.get("classification") == "unconditional_direct"
    ]
    typed = [
        edge
        for edge in edges
        if edge.get("classification") == "typed_receiver_declared_target"
    ]
    unclassified = [
        edge
        for edge in edges
        if edge.get("classification")
        not in ("unconditional_direct", "typed_receiver_declared_target")
    ]
    return {
        "unconditional_direct": unconditional,
        "typed_receiver_declared_target": typed,
        "unclassified": unclassified,
    }


def score_operation(
    operation: str, result: dict[str, Any], gold: dict[str, Any]
) -> dict[str, Any]:
    if operation.startswith(("zoekt.", "codemap.")):
        reference_scoring = {
            "status": "unsupported",
            "score": None,
            "reason": "lexical search is not symbol-reference evidence",
        }
    elif operation.endswith(".call_hierarchy"):
        reference_scoring = {
            "status": "unsupported",
            "score": None,
            "reason": "call hierarchy reports edges, not symbol references",
        }
    elif not operation.endswith(".references"):
        reference_scoring = {
            "status": "unsupported",
            "score": None,
            "reason": "operation does not report symbol references",
        }
    else:
        reference_scoring = score_references(
            gold.get("references", []),
            result,
            gold_complete=gold.get("references_complete") is True,
        )
    categories = _edge_categories(gold)
    if gold.get("edges_complete") is not True:
        edge_scoring = typed_scoring = {
            "status": "gold-incomplete",
            "score": None,
            "reason": "reviewed edges are not a comprehensive caller set",
        }
    else:
        edge_scoring = (
            score_edges(categories["unconditional_direct"], result)
            if categories["unconditional_direct"]
            else {
                "status": "unsupported",
                "score": None,
                "reason": "no unconditional_direct gold edges",
            }
        )
        typed_scoring = (
            score_edges(categories["typed_receiver_declared_target"], result)
            if categories["typed_receiver_declared_target"]
            else {
                "status": "unsupported",
                "score": None,
                "reason": "no typed_receiver_declared_target gold edges",
            }
        )
    scored: dict[str, Any] = {
        "reference_scoring": reference_scoring,
        "edge_scoring": edge_scoring,
        "typed_target_scoring": typed_scoring,
        "unclassified_gold_edges": categories["unclassified"],
        "inferred_edge_classes": sorted(
            {
                edge.get("classification", "unclassified")
                for edge in gold.get("inferred_edges", [])
            }
        ),
        "separate_gold_category_counts": {
            field: len(gold.get(field, []))
            for field in (
                "inferred_edges",
                "type_only_relations",
                "property_relations",
                "decorator_relations",
                "source_visible_invocations",
                "negative_controls",
            )
        },
    }
    wrong = result.get("wrong_environment")
    if isinstance(wrong, dict):
        scored["wrong_environment_scoring"] = {
            "reference_scoring": (
                score_references(
                    gold.get("references", []),
                    wrong,
                    gold_complete=gold.get("references_complete") is True,
                )
                if operation.endswith(".references")
                and not operation.endswith(".call_hierarchy")
                and not operation.startswith(("zoekt.", "codemap."))
                else reference_scoring
            ),
            "edge_scoring": (
                score_edges(categories["unconditional_direct"], wrong)
                if gold.get("edges_complete") is True
                and categories["unconditional_direct"]
                else edge_scoring
            ),
            "typed_target_scoring": (
                score_edges(categories["typed_receiver_declared_target"], wrong)
                if gold.get("edges_complete") is True
                and categories["typed_receiver_declared_target"]
                else typed_scoring
            ),
        }
    if operation.startswith(("pyrefly-scip.", "pyrefly.")):
        provenance = result.get("provenance") or {}
        comparison = (
            result.get("environment_comparison")
            or provenance.get("environment_comparison")
            or {}
        )
        environment_status = result.get(
            "environment_status", provenance.get("environment_status", "unverified")
        )
        eligible = (
            environment_status == "matched" and comparison.get("status") == "matched"
        )
        reason = (
            result.get("environment_reason", provenance.get("environment_reason"))
            or comparison.get("reason")
            or "environment equivalence is not verified"
        )
        scored["matched_condition"] = {
            "eligible": eligible,
            "reason": None if eligible else reason,
        }
    return scored


def operation_coverage(
    operations: dict[str, dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    required = (
        "zoekt.find",
        "ast-grep.references",
        "tree-sitter.references",
        "codemap.find",
        "pyrefly.references",
        "pyrefly.call_hierarchy",
        "pyrefly-scip.references",
        "repowise.references",
        "repowise.call_hierarchy",
    )
    results = dict(operations)
    for name in required:
        results.setdefault(
            name,
            {
                "status": "unavailable",
                "complete": False,
                "edges": [],
                "references": [],
                "raw": None,
                "invocation": [],
                "reason": "operation adapter did not return an outcome",
                "provenance": {},
            },
        )
    unsupported = {
        "zoekt.call_hierarchy": "lexical search does not provide call hierarchy",
        "ast-grep.call_hierarchy": "syntax matching does not provide resolved call hierarchy",
        "tree-sitter.call_hierarchy": "syntax parsing does not provide resolved call hierarchy",
        "codemap.call_hierarchy": "Codemap find does not provide native call hierarchy",
        "pyrefly-scip.call_hierarchy": "SCIP references do not establish native call hierarchy",
    }
    for name, reason in unsupported.items():
        results[name] = {
            "status": "unsupported",
            "complete": False,
            "edges": [],
            "references": [],
            "raw": None,
            "invocation": [],
            "reason": reason,
            "provenance": {"operation": "call_hierarchy"},
        }
    return results


def independent_roots(
    producers: list[str], dependencies: dict[str, list[str] | None]
) -> dict[str, Any]:
    """Return distinct root producers; unknown dependencies never prove independence."""
    roots: set[str] = set()
    unknown: set[str] = set()

    def visit(name: str, stack: set[str]) -> None:
        if name in stack or name not in dependencies or dependencies[name] is None:
            unknown.add(name)
            return
        deps = dependencies[name]
        if not deps:
            roots.add(name)
            return
        for dependency in deps:
            visit(dependency, stack | {name})

    for producer in producers:
        visit(producer, set())
    return {
        "roots": sorted(roots),
        "unknown": sorted(unknown),
        "independence_verified": not unknown and len(roots) >= 2,
    }


def git_snapshot_state(root: Path) -> dict[str, Any]:
    """Record repository revision and dirty/untracked files when available."""
    try:
        head = subprocess.run(
            ["git", "-C", str(root), "rev-parse", "HEAD"],
            env=clean_env(),
            capture_output=True,
            text=True,
            check=False,
        )
        status = subprocess.run(
            ["git", "-C", str(root), "status", "--porcelain", "--untracked-files=all"],
            env=clean_env(),
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError as exc:
        return {"status": "unavailable", "error": str(exc)}
    if head.returncode:
        return {
            "status": "unavailable",
            "error": head.stderr.strip() or "not a git worktree",
        }
    return {
        "status": "available",
        "head": head.stdout.strip(),
        "dirty": bool(status.stdout.strip()),
        "status_porcelain": status.stdout.splitlines(),
        "status_error": status.stderr.strip() or None,
    }


_ENV_SCRIPT = r"""import hashlib, importlib.metadata as m, json, pathlib, platform, sys, sysconfig

def sha(path):
    try: return hashlib.sha256(path.read_bytes()).hexdigest()
    except (OSError, ValueError): return None

dists = []
for d in m.distributions():
    name = d.metadata.get('Name')
    if not name: continue
    files = list(d.files or [])
    record = next((p for p in files if str(p).endswith('.dist-info/RECORD')), None)
    metadata = next((p for p in files if str(p).endswith('.dist-info/METADATA')), None)
    dists.append({'name': name, 'version': d.version,
                  'metadata_sha256': sha(pathlib.Path(d.locate_file(metadata))) if metadata else None,
                  'record_sha256': sha(pathlib.Path(d.locate_file(record))) if record else None,
                  'files': sorted(str(p).replace('\\', '/') for p in files if str(p).endswith(('.py', '.pyi')))})
dists.sort(key=lambda x: (x['name'].lower().replace('_', '-'), x['version']))
print(json.dumps({'executable': str(pathlib.Path(sys.executable).resolve()), 'version': sys.version,
                  'major_minor': '%d.%d' % sys.version_info[:2], 'cache_tag': sys.implementation.cache_tag,
                  'soabi': sysconfig.get_config_var('SOABI'), 'platform': platform.platform(),
                  'distributions': dists}, sort_keys=True))"""


def clean_env() -> dict[str, str]:
    env = os.environ.copy()
    env.pop("PYTHONPATH", None)
    env["PYTHONNOUSERSITE"] = "1"
    return env


def interpreter_descriptor(interpreter: Path) -> dict[str, Any]:
    interpreter = interpreter.resolve(strict=True)
    completed = subprocess.run(
        [str(interpreter), "-c", _ENV_SCRIPT],
        env=clean_env(),
        capture_output=True,
        text=True,
        check=False,
    )
    if completed.returncode:
        raise RuntimeError(f"interpreter descriptor failed: {completed.stderr}")
    data = json.loads(completed.stdout)
    data["interpreter_sha256"] = file_digest(interpreter)
    data["digest"] = canonical_digest(data)
    return data


SCIP_SCHEMA_REVISION = "27511a87ba3a6a86d29013e38deff480d4d0e919"
SCIP_SCHEMA_URL = f"https://raw.githubusercontent.com/scip-code/scip/{SCIP_SCHEMA_REVISION}/scip.proto"


def prepare_tooling(
    output: Path, bindings: Path, requested_python: Path | None = None
) -> tuple[Path | None, dict[str, Any]]:
    """Create isolated query tooling and generate pinned SCIP protobuf bindings."""
    existing = output / "tooling-setup.json"
    if existing.is_file():
        setup = json.loads(existing.read_text(encoding="utf-8"))
        python = Path(setup.get("python", ""))
        schema = output / "scip-schema" / "scip.proto"
        if (
            setup.get("status") == "available"
            and setup.get("schema_revision") == SCIP_SCHEMA_REVISION
            and Path(setup.get("bindings", "")).resolve() == bindings.resolve()
            and python.is_file()
            and (bindings / "scip_pb2.py").is_file()
            and schema.is_file()
            and file_digest(schema) == setup.get("schema_sha256")
        ):
            return python, setup

    tooling_root = output / "tooling-venv"
    setup: dict[str, Any] = {
        "schema_revision": SCIP_SCHEMA_REVISION,
        "schema_url": SCIP_SCHEMA_URL,
        "status": "error",
        "commands": [],
    }
    try:
        requested = (
            requested_python.resolve(strict=True)
            if requested_python is not None
            else Path(sys.executable).resolve(strict=True)
        )
        make_venv = [str(requested), "-m", "venv", str(tooling_root)]
        made = subprocess.run(
            make_venv,
            env=clean_env(),
            cwd=output,
            capture_output=True,
            text=True,
            check=False,
        )
        setup["commands"].append(
            {
                "argv": make_venv,
                "returncode": made.returncode,
                "stdout": made.stdout,
                "stderr": made.stderr,
            }
        )
        if made.returncode:
            raise RuntimeError(
                f"tooling virtual environment creation failed: {made.stderr.strip()}"
            )
        python = tooling_root / (
            "Scripts/python.exe" if os.name == "nt" else "bin/python"
        )
        wheels = output / "tooling-wheels"
        wheels.mkdir(parents=True, exist_ok=True)
        download = [
            str(python),
            "-m",
            "pip",
            "download",
            "--only-binary=:all:",
            "--dest",
            str(wheels),
            "protobuf",
            "grpcio-tools",
            "psutil",
        ]
        downloaded = subprocess.run(
            download,
            env=clean_env(),
            cwd=output,
            capture_output=True,
            text=True,
            check=False,
        )
        setup["commands"].append(
            {
                "argv": download,
                "returncode": downloaded.returncode,
                "stdout": downloaded.stdout,
                "stderr": downloaded.stderr,
            }
        )
        if downloaded.returncode:
            raise RuntimeError(
                f"tooling wheel download failed: {downloaded.stderr.strip()}"
            )
        wheel_hashes = {
            wheel.name: file_digest(wheel) for wheel in sorted(wheels.glob("*.whl"))
        }
        if not wheel_hashes:
            raise RuntimeError("pip download produced no wheels")
        install = [
            str(python),
            "-m",
            "pip",
            "install",
            "--no-index",
            "--find-links",
            str(wheels),
            "protobuf",
            "grpcio-tools",
            "psutil",
        ]
        installed = subprocess.run(
            install,
            env=clean_env(),
            cwd=output,
            capture_output=True,
            text=True,
            check=False,
        )
        setup["commands"].append(
            {
                "argv": install,
                "returncode": installed.returncode,
                "stdout": installed.stdout,
                "stderr": installed.stderr,
            }
        )
        if installed.returncode:
            raise RuntimeError(
                f"tooling wheel install failed: {installed.stderr.strip()}"
            )
        schema_dir = output / "scip-schema"
        schema_dir.mkdir(parents=True, exist_ok=True)
        schema_path = schema_dir / "scip.proto"
        with urllib.request.urlopen(SCIP_SCHEMA_URL, timeout=30) as response:
            schema_bytes = response.read()
        schema_path.write_bytes(schema_bytes)
        setup["schema_sha256"] = hashlib.sha256(schema_bytes).hexdigest()
        bindings.mkdir(parents=True, exist_ok=True)
        protoc = [
            str(python),
            "-m",
            "grpc_tools.protoc",
            f"-I{schema_dir}",
            f"--python_out={bindings}",
            f"--pyi_out={bindings}",
            str(schema_path),
        ]
        generated = subprocess.run(
            protoc,
            env=clean_env(),
            cwd=output,
            capture_output=True,
            text=True,
            check=False,
        )
        setup["commands"].append(
            {
                "argv": protoc,
                "returncode": generated.returncode,
                "stdout": generated.stdout,
                "stderr": generated.stderr,
            }
        )
        if generated.returncode:
            raise RuntimeError(
                f"SCIP protobuf generation failed: {generated.stderr.strip()}"
            )
        versions_script = "import importlib.metadata as m,json; print(json.dumps({n:m.version(n) for n in ('protobuf','grpcio-tools','psutil')},sort_keys=True))"
        versions = subprocess.run(
            [str(python), "-c", versions_script],
            env=clean_env(),
            cwd=output,
            capture_output=True,
            text=True,
            check=False,
        )
        if versions.returncode:
            raise RuntimeError(
                f"tooling version capture failed: {versions.stderr.strip()}"
            )
        setup.update(
            status="available",
            python=str(python.resolve()),
            versions=json.loads(versions.stdout),
            wheel_sha256=wheel_hashes,
            bindings=str(bindings.resolve()),
        )
        return python.resolve(), setup
    except (OSError, RuntimeError, ValueError, json.JSONDecodeError) as exc:
        setup["status"] = "unavailable"
        setup["error"] = str(exc)
        return None, setup


def scip_environment(descriptor: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        {"name": dist["name"], "version": dist["version"], "files": dist["files"]}
        for dist in descriptor["distributions"]
    ]


def copy_source(root: Path, destination: Path, files: dict[str, str]) -> None:
    if destination.exists():
        if source_manifest(destination) != files:
            raise InvalidGold(
                f"existing source copy does not match manifest: {destination}"
            )
        return
    destination.mkdir(parents=True)
    for relative, digest in files.items():
        source = _source_path(root, relative)
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        if file_digest(target) != digest:
            raise InvalidGold(f"source changed while copying: {relative}")


def _manifest_roots(fixture: Path) -> list[tuple[str, Path, dict[str, Any]]]:
    path = fixture / "manifest.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    result: list[tuple[str, Path, dict[str, Any]]] = []
    for case in data.get("cases", []):
        root = _case_root(fixture, case["root"])
        manifest = {
            "queries": case.get("queries", []),
            **{k: v for k, v in case.items() if k in ("source_digest",)},
        }
        source_files = validate_manifest(root, manifest)
        manifest["_source_files"] = source_files
        result.append((case["id"], root, manifest))
    if not result:
        raise InvalidGold("fixture manifest has no cases")
    return result


def run_ast_grep_control(output: Path) -> dict[str, Any]:
    """Require the real capped adapter to find annotated/unannotated defs and a call."""
    from .tool_experiment import default_adapters

    control_root = output / "ast-grep-control"
    control_root.mkdir(parents=True, exist_ok=True)
    source = control_root / "control.py"
    source.write_text(
        "def control_annotated(value: int) -> int:\n"
        "    return value\n\n"
        "def control_unannotated(value):\n"
        "    return value\n\n"
        "def control_caller():\n"
        "    control_annotated(1)\n"
        "    return control_unannotated(2)\n",
        encoding="utf-8",
    )
    adapter = default_adapters(control_root / "indexes")["ast-grep"]
    checks: dict[str, Any] = {}

    def fail(message: str) -> None:
        report = {
            "status": "failed",
            "cpu_limit_percent": 10,
            "checks": checks,
            "error": message,
        }
        (output / "ast-grep-control.json").write_text(
            json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        raise RuntimeError(message)

    expected = {"control_annotated": 1, "control_unannotated": 4}
    for symbol, line in expected.items():
        result = adapter({"language": "python", "ast_definition": symbol}, control_root)
        # pyrefly: ignore[missing-attribute]
        verified = [_source_verify(item, control_root) for item in result.evidence]
        # pyrefly: ignore[missing-attribute]
        checks[symbol] = result.model_dump()
        # pyrefly: ignore[missing-attribute]
        if result.status != "available" or not any(
            item.verified is True and item.start_line == line for item in verified
        ):
            fail(
                # pyrefly: ignore[missing-attribute]
                f"real ast-grep definition control failed for {symbol}: {result.error or result.raw!r}"
            )
    call = adapter(
        {"language": "python", "pattern": "control_annotated(1)"}, control_root
    )
    # pyrefly: ignore[missing-attribute]
    verified_calls = [_source_verify(item, control_root) for item in call.evidence]
    # pyrefly: ignore[missing-attribute]
    checks["known_call"] = call.model_dump()
    # pyrefly: ignore[missing-attribute]
    if call.status != "available" or not any(
        item.verified is True and item.start_line == 8 for item in verified_calls
    ):
        # pyrefly: ignore[missing-attribute]
        fail(f"real ast-grep call control failed: {call.error or call.raw!r}")
    report = {"status": "passed", "cpu_limit_percent": 10, "checks": checks}
    (output / "ast-grep-control.json").write_text(
        json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return report


def _operation_producer(operation: str) -> str | None:
    if operation.startswith("zoekt."):
        return "zoekt"
    if operation.startswith("ast-grep."):
        return "ast-grep"
    if operation.startswith("tree-sitter."):
        return "tree-sitter"
    if operation.startswith("codemap."):
        return "codemap"
    if operation.startswith("repowise."):
        return "repowise"
    if operation.startswith("pyrefly-scip."):
        return "pyrefly-scip"
    if operation.startswith("pyrefly."):
        return "pyrefly"
    return None


def edge_corroboration(
    gold: list[dict[str, Any]],
    operations: dict[str, dict[str, Any]],
    dependencies: dict[str, list[str] | None],
) -> list[dict[str, Any]]:
    gold = [
        edge for edge in gold if edge.get("classification") == "unconditional_direct"
    ]
    dependencies = dict(dependencies)
    records = []
    for name, result in operations.items():
        if name.startswith("codemap."):
            provenance = result.get("provenance", {})
            declared = provenance.get("depends_on", provenance.get("dependency"))
            if declared == "ast-grep" or declared == ["ast-grep"]:
                dependencies["codemap"] = ["ast-grep"]
    for expected in gold:
        try:
            expected_key = edge_key(expected)
        except (KeyError, TypeError, ValueError):
            records.append(
                {
                    "edge": expected,
                    "status": "ambiguous",
                    "reason": "gold edge has incomplete ranges",
                }
            )
            continue
        supporters = []
        for name, result in operations.items():
            if (
                result.get("edge_kind") != "native-complete"
                or result.get("status") != "available"
                or result.get("complete") is not True
            ):
                continue
            producer = _operation_producer(name)
            try:
                matches = any(
                    edge_key(candidate) == expected_key
                    for candidate in result.get("edges", [])
                )
            except (KeyError, TypeError, ValueError):
                continue
            if matches and producer:
                supporters.append({"operation": name, "producer": producer})
        roots = independent_roots(
            [item["producer"] for item in supporters], dependencies
        )
        records.append(
            {
                "edge": expected,
                # pyrefly: ignore[bad-assignment]
                "supporters": supporters,
                **roots,
                # pyrefly: ignore[bad-assignment]
                "corroborated": len(roots["roots"]) >= 2,
            }
        )
    return records


def _measurement_median(result: dict[str, Any], mode: str) -> str:
    measurement = result.get("measurement")
    if not isinstance(measurement, dict):
        return "—"
    sample_set = measurement.get(mode)
    if not isinstance(sample_set, dict):
        return "—"
    median = sample_set.get("median_elapsed_seconds")
    if median is None:
        return str(sample_set.get("status", "unavailable"))
    return f"{median:.4f}s"


def _write_reports(
    output: Path,
    tier: str,
    cases: list[dict[str, Any]],
    descriptor: dict[str, Any],
    dependencies: dict[str, list[str] | None],
) -> None:
    report = {
        "tier": tier,
        "environment": descriptor,
        "cases": cases,
        "dependency_graph": dependencies,
        "matched_condition_policy": "SCIP/Pyrefly results are eligible only when environment_status and environment_comparison.status are both matched.",
        "limitations": [
            "One fixture suite and one source snapshot are not general proof.",
            "Windows filesystem cache was not flushed; cold means a fresh process.",
        ],
    }
    (output / f"{tier}-report.json").write_text(
        json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    lines = [
        f"# Python tool experiment: {tier}",
        "",
        "One fixture suite and one source snapshot are not general proof.",
        "",
        f"Environment descriptor: `{descriptor.get('digest')}`",
        "",
        "References are scored only when gold.references_complete is true; reviewed anchor subsets are reported as incomplete.",
        "Cold is five fresh processes, without flushing the filesystem cache; warm is supported only for persistent APIs.",
        "Matched-condition eligibility requires both explicit environment status and environment comparison to be matched; unverified conditions are excluded.",
        "Memory samples are 10 ms sampled lower bounds; per-process OS peaks are not simultaneous.",
        "",
        "## Dependency graph",
        "",
        "```json",
        json.dumps(dependencies, indent=2, sort_keys=True),
        "```",
        "",
    ]
    for case in cases:
        lines.extend(
            [
                f"## {case['id']}",
                "",
                f"Source digest: `{case.get('source_digest')}`",
                "",
            ]
        )
        for query in case.get("queries", []):
            lines.extend(
                [
                    f"### {query['id']}",
                    "",
                    "| Operation | Availability | References | Unconditional edges | Typed targets | Matched condition | Cold median | Warm median |",
                    "|---|---|---|---|---|---|---|---|",
                ]
            )
            operations = query.get("operations", {})
            for tool, result in operations.items():
                refs = result.get("reference_scoring", {}).get("score")
                edges = result.get("edge_scoring", {}).get("score")
                typed = result.get("typed_target_scoring", {}).get("score")
                condition = result.get("matched_condition")
                eligibility = (
                    "—"
                    if condition is None
                    else "eligible"
                    if condition.get("eligible")
                    else condition.get("reason", "excluded")
                )
                lines.append(
                    f"| `{tool}` | {result.get('status')} | {json.dumps(refs, sort_keys=True) if refs is not None else result.get('reference_scoring', {}).get('reason', 'not scored')} | {json.dumps(edges, sort_keys=True) if edges is not None else result.get('edge_scoring', {}).get('reason', 'not supported')} | {json.dumps(typed, sort_keys=True) if typed is not None else result.get('typed_target_scoring', {}).get('reason', 'not supported')} | {eligibility} | {_measurement_median(result, 'cold')} | {_measurement_median(result, 'warm')} |"
                )
            gold = query.get("gold", {})
            edge_classes = {}
            for edge in gold.get("edges", []):
                label = edge.get("classification", "unclassified")
                edge_classes[label] = edge_classes.get(label, 0) + 1
            category_counts = {
                field: len(gold.get(field, []))
                for field in (
                    "inferred_edges",
                    "type_only_relations",
                    "property_relations",
                    "decorator_relations",
                    "source_visible_invocations",
                    "negative_controls",
                )
            }
            inferred_classes = sorted(
                {
                    edge.get("classification", "unclassified")
                    for edge in gold.get("inferred_edges", [])
                }
            )
            lines.extend(
                [
                    "",
                    f"Reference gold complete: `{gold.get('references_complete', 'unspecified')}`",
                    f"Gold edge classes (kept separate): `{json.dumps(edge_classes, sort_keys=True)}`",
                    f"Inferred edge classes (not runtime edges): `{json.dumps(inferred_classes, sort_keys=True)}`",
                    f"Other gold category counts: `{json.dumps(category_counts, sort_keys=True)}`",
                ]
            )
            corroboration = query.get("corroboration", [])
            lines.extend(
                [
                    "",
                    "Corroboration (only verified independent roots count):",
                    "```json",
                    json.dumps(corroboration, indent=2, sort_keys=True),
                    "```",
                    "",
                ]
            )
    (output / f"{tier}-report.md").write_text("\n".join(lines), encoding="utf-8")


def run_python_experiment(
    fixture: Path,
    medium: Path,
    output: Path,
    interpreter: Path,
    scip_bindings: Path,
    tooling_python: Path | None = None,
) -> dict[str, Any]:
    from .python_tool_operations import run_operations

    fixture, medium, output = fixture.resolve(), medium.resolve(), output.resolve()
    if (
        output == fixture
        or fixture.is_relative_to(output)
        or output.is_relative_to(fixture)
        or output == medium
        or output.is_relative_to(medium)
        or medium.is_relative_to(output)
    ):
        raise ValueError(
            "output must be separate from fixture and medium source inputs"
        )
    fixture_roots = _manifest_roots(fixture)
    medium_manifest = json.loads((medium / "gold.json").read_text(encoding="utf-8"))
    medium_files = source_manifest(medium)
    medium_git = {
        "source": medium_manifest.get("source_git"),
        "snapshot": git_snapshot_state(medium),
    }
    expected_digest = medium_manifest.get("source_digest")
    if expected_digest is not None and expected_digest != canonical_digest(
        medium_files
    ):
        raise InvalidGold("medium source digest mismatch")
    if not isinstance(medium_manifest.get("queries"), list):
        raise InvalidGold("medium gold must contain a queries list")
    for query in medium_manifest["queries"]:
        validate_query(medium, query)
    binding_path = scip_bindings.resolve()
    if binding_path.is_relative_to(fixture) or binding_path.is_relative_to(medium):
        raise ValueError("SCIP bindings output must not be inside either source input")
    output.mkdir(parents=True, exist_ok=True)
    ast_grep_control = run_ast_grep_control(output)
    tooling_path, tooling_setup = prepare_tooling(output, binding_path, tooling_python)
    descriptor = interpreter_descriptor(interpreter)
    if tooling_path is not None:
        descriptor["tooling_interpreter"] = str(tooling_path)
    (output / "tooling-setup.json").write_text(
        json.dumps(tooling_setup, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    (output / "environment-descriptor.json").write_text(
        json.dumps(descriptor, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    tiers: dict[str, list[dict[str, Any]]] = {"fixture": [], "medium": []}
    dependency_graph: dict[str, list[str] | None] = {
        "zoekt": [],
        "ast-grep": [],
        "tree-sitter": [],
        "pyrefly-scip": ["pyrefly"],
        "pyrefly": [],
        "repowise": None,
        "codemap": None,
    }
    for case_id, root, manifest in fixture_roots:
        case_dir = output / "fixture" / case_id
        case_dir.mkdir(parents=True, exist_ok=True)
        case_files = manifest["_source_files"]
        snapshot = case_dir / "source"
        (case_dir / "source-manifest.json").write_text(
            json.dumps(
                {
                    "files": case_files,
                    "file_count": len(case_files),
                    "digest": canonical_digest(case_files),
                },
                indent=2,
                sort_keys=True,
            )
            + "\n",
            encoding="utf-8",
        )
        (case_dir / "gold-manifest.json").write_text(
            json.dumps({"queries": manifest["queries"]}, indent=2, sort_keys=True)
            + "\n",
            encoding="utf-8",
        )
        copy_source(root, snapshot, case_files)
        query_reports = []
        for query in manifest["queries"]:
            operations = operation_coverage(
                run_operations(
                    snapshot,
                    query,
                    case_dir,
                    interpreter,
                    descriptor,
                    scip_bindings,
                    "fixture",
                )
            )
            scored = {
                name: {**result, **score_operation(name, result, query["gold"])}
                for name, result in operations.items()
            }
            query_reports.append(
                {
                    "id": query["id"],
                    "gold": query["gold"],
                    "operations": scored,
                    "corroboration": edge_corroboration(
                        query["gold"].get("edges", []), operations, dependency_graph
                    ),
                }
            )
        if source_manifest(root) != case_files:
            raise InvalidGold(f"fixture source mutated during queries: {case_id}")
        if source_manifest(snapshot) != case_files:
            raise InvalidGold(f"fixture source copy mutated during queries: {case_id}")
        tiers["fixture"].append(
            {
                "id": case_id,
                "source_digest": canonical_digest(case_files),
                "files": case_files,
                "queries": query_reports,
            }
        )
    medium_dir = output / "medium"
    medium_dir.mkdir(parents=True, exist_ok=True)
    medium_snapshot = medium_dir / "source"
    copy_source(medium, medium_snapshot, medium_files)
    (medium_dir / "source-manifest.json").write_text(
        json.dumps(
            {
                "files": medium_files,
                "file_count": len(medium_files),
                "digest": canonical_digest(medium_files),
                "git": medium_git,
            },
            indent=2,
            sort_keys=True,
        )
        + "\n",
        encoding="utf-8",
    )
    (medium_dir / "gold-manifest.json").write_text(
        json.dumps(medium_manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    medium_queries = []
    for query in medium_manifest["queries"]:
        operations = operation_coverage(
            run_operations(
                medium_snapshot,
                query,
                medium_dir,
                interpreter,
                descriptor,
                scip_bindings,
                "medium",
            )
        )
        scored = {
            name: {**result, **score_operation(name, result, query["gold"])}
            for name, result in operations.items()
        }
        medium_queries.append(
            {
                "id": query["id"],
                "gold": query["gold"],
                "operations": scored,
                "corroboration": edge_corroboration(
                    query["gold"].get("edges", []), operations, dependency_graph
                ),
            }
        )
    if source_manifest(medium) != medium_files:
        raise InvalidGold("medium source mutated during queries")
    if source_manifest(medium_snapshot) != medium_files:
        raise InvalidGold("medium source copy mutated during queries")
    tiers["medium"].append(
        {
            "id": "medium",
            "source_digest": canonical_digest(medium_files),
            "files": medium_files,
            "git": medium_git,
            "queries": medium_queries,
        }
    )
    for tier, cases in tiers.items():
        _write_reports(output, tier, cases, descriptor, dependency_graph)
    report = {
        "environment": descriptor,
        "tooling_setup": tooling_setup,
        "ast_grep_control": ast_grep_control,
        "dependency_graph": dependency_graph,
        "tiers": tiers,
        "matched_condition_policy": "SCIP/Pyrefly results are eligible only when environment_status and environment_comparison.status are both matched.",
        "limitations": [
            "One fixture suite and one source snapshot are not general proof.",
            "Cold samples use five fresh processes; the filesystem cache was not flushed.",
            "Memory values are sampled lower bounds; OS peak values are per-process, not simultaneous.",
        ],
    }
    (output / "report.json").write_text(
        json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    markdown = [
        "# Python tool experiment",
        "",
        f"Ast-grep control: **{ast_grep_control['status']}** (10% CPU cap).",
        f"Tooling bootstrap: **{tooling_setup['status']}**; schema revision `{tooling_setup['schema_revision']}`.",
        "One fixture suite and one source snapshot are not general proof.",
        "",
    ]
    for tier in ("fixture", "medium"):
        markdown.append((output / f"{tier}-report.md").read_text(encoding="utf-8"))
    (output / "report.md").write_text("\n\n".join(markdown), encoding="utf-8")
    return {"fixture": tiers["fixture"], "medium": tiers["medium"]}


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixture", type=Path, required=True)
    parser.add_argument("--medium", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--interpreter", type=Path, required=True)
    parser.add_argument("--scip-bindings", type=Path, required=True)
    parser.add_argument("--tooling-python", type=Path)
    args = parser.parse_args(argv)
    try:
        run_python_experiment(
            args.fixture,
            args.medium,
            args.output,
            args.interpreter,
            args.scip_bindings,
            args.tooling_python,
        )
    except (
        InvalidGold,
        OSError,
        RuntimeError,
        ValueError,
        KeyError,
        json.JSONDecodeError,
    ) as exc:
        print(f"python tool experiment failed: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
