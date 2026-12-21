"""Isolated native operations for the opt-in Python comparison.

References, syntactic candidates and call edges deliberately remain separate.
An environment descriptor is an input, not evidence of equivalent resolution.
"""

from __future__ import annotations

import ast
import base64
import binascii
import hashlib
import json
import os
import re
import shutil
import statistics
import subprocess
import time
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse
from urllib.request import url2pathname

from .tool_experiment import Evidence, _extract, _run, _source_verify


def _env(output: Path) -> dict[str, str]:
    env = os.environ.copy()
    env.pop("PYTHONPATH", None)
    env["PYTHONNOUSERSITE"] = "1"
    # Prevent tool-specific global configuration and caches from affecting inputs.
    env["HOME"] = str(output / "home")
    env["USERPROFILE"] = str(output / "home")
    env["XDG_CONFIG_HOME"] = str(output / "config")
    env["XDG_CACHE_HOME"] = str(output / "cache")
    return env


def _result(status: str, reason: str = "", **values: Any) -> dict[str, Any]:
    return {
        "status": status,
        "complete": False,
        "edges": [],
        "references": [],
        "reason": reason,
        "raw": None,
        "provenance": {},
        "invocation": [],
        **values,
    }


def _command(
    argv: list[str], cwd: Path, env: dict[str, str], timeout: int = 300
) -> dict[str, Any]:
    start = time.perf_counter()
    try:
        proc = subprocess.run(
            argv,
            cwd=cwd,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return {
            "status": "unavailable",
            "error": str(exc),
            "invocation": argv,
            "duration_seconds": time.perf_counter() - start,
        }
    return {
        "status": "available" if proc.returncode == 0 else "error",
        "returncode": proc.returncode,
        "stdout": proc.stdout,
        "stderr": proc.stderr,
        "invocation": argv,
        "duration_seconds": time.perf_counter() - start,
    }


def _json(text: str) -> Any:
    try:
        return json.loads(text)
    except (ValueError, TypeError):
        try:
            return [json.loads(line) for line in text.splitlines() if line.strip()]
        except (ValueError, AttributeError):
            return None


def _path(root: Path, value: str) -> str | None:
    if value.startswith("file:"):
        value = url2pathname(unquote(urlparse(value).path))
        if (
            os.name == "nt"
            and value.startswith("/")
            and len(value) > 2
            and value[2] == ":"
        ):
            value = value[1:]
    p = Path(value)
    try:
        return (
            (p if p.is_absolute() else root / p)
            .resolve()
            .relative_to(root.resolve())
            .as_posix()
        )
    except ValueError:
        return None


def _zoekt_evidence(raw: Any, root: Path) -> list[dict[str, Any]]:
    """Normalize verified native Zoekt line matches as lexical evidence."""
    records = raw if isinstance(raw, list) else [raw]
    lines_by_path: dict[str, list[bytes] | None] = {}
    seen: set[tuple[str, int]] = set()
    evidence: list[dict[str, Any]] = []
    for record in records:
        if (
            not isinstance(record, dict)
            or not isinstance(record.get("FileName"), str)
            or not record["FileName"]
        ):
            continue
        path = _path(root, record["FileName"])
        matches = record.get("LineMatches")
        if not path or not isinstance(matches, list):
            continue
        if path not in lines_by_path:
            try:
                lines_by_path[path] = (
                    (root / path).read_bytes().splitlines(keepends=True)
                )
            except OSError:
                lines_by_path[path] = None
        lines = lines_by_path[path]
        if lines is None:
            continue
        for match in matches:
            if not isinstance(match, dict):
                continue
            number, encoded, fragments = (
                match.get("LineNumber"),
                match.get("Line"),
                match.get("LineFragments"),
            )
            if (
                type(number) is not int
                or not 1 <= number <= len(lines)
                or not isinstance(encoded, str)
            ):
                continue
            try:
                line = base64.b64decode(encoded, validate=True)
            except (ValueError, binascii.Error):
                continue
            if line != lines[number - 1] or not isinstance(fragments, list):
                continue
            if not any(
                isinstance(fragment, dict)
                and type(fragment.get("LineOffset")) is int
                and type(fragment.get("MatchLength")) is int
                and fragment["LineOffset"] >= 0
                and fragment["MatchLength"] > 0
                and fragment["LineOffset"] + fragment["MatchLength"] <= len(line)
                for fragment in fragments
            ):
                continue
            if (path, number) not in seen:
                seen.add((path, number))
                evidence.append(
                    Evidence(
                        path=path, start_line=number, end_line=number, verified=True
                    ).model_dump()
                )
    return evidence


def _utf16_column(text: str, offset: int) -> int:
    used = 0
    for i, character in enumerate(text):
        if used == offset:
            return i + 1
        used += len(character.encode("utf-16-le")) // 2
        if used > offset:
            raise ValueError("UTF-16 position splits a surrogate pair")
    if used == offset:
        return len(text) + 1
    raise ValueError("UTF-16 position outside line")


def _lsp_location(root: Path, location: dict[str, Any]) -> dict[str, Any] | None:
    path = _path(root, str(location.get("uri", location.get("path", ""))))
    span = location.get("range")
    if not path or not isinstance(span, dict):
        return None
    try:
        start, end = span["start"], span["end"]
        lines = (root / path).read_text(encoding="utf-8").split("\n")
        sl, el = start["line"], end["line"]
        if min(sl, el, start["character"], end["character"]) < 0:
            return None
        return {
            "path": path,
            "line": sl + 1,
            "column": _utf16_column(lines[sl], start["character"]),
            "end_line": el + 1,
            "end_column": _utf16_column(lines[el], end["character"]),
        }
    except (KeyError, TypeError, IndexError, OSError, UnicodeError, ValueError):
        return None


def _locations(root: Path, raw: Any) -> list[dict[str, Any]]:
    if isinstance(raw, list):
        return [item for value in raw for item in _locations(root, value)]
    if isinstance(raw, dict):
        location = _lsp_location(root, raw)
        if location:
            return [location]
        return [item for value in raw.values() for item in _locations(root, value)]
    return []


def _copy(root: Path, dest: Path) -> None:
    if not dest.exists():
        shutil.copytree(
            root,
            dest,
            ignore=shutil.ignore_patterns(
                ".git", ".venv", "__pycache__", ".pytest_cache", ".repowise", "*.scip"
            ),
        )


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _pyrefly_config_text(version: str, interpreter: Path) -> str:
    return (
        f"python-version = {json.dumps(version)}\n"
        f"python-interpreter-path = {json.dumps(str(interpreter))}\n"
        'search-path = ["."]\n'
    )


def _setup(
    root: Path, output: Path, interpreter: Path, descriptor: dict[str, Any], tier: str
) -> dict[str, Any]:
    """Build each index once per isolated source root and retain diagnostics."""
    state_path = output / "operations-indexes.json"
    if state_path.exists():
        state = json.loads(state_path.read_text(encoding="utf-8"))
        if state.get("source_root") != str(root.resolve()) or state.get(
            "descriptor_digest"
        ) != descriptor.get("digest"):
            raise ValueError(
                "index state belongs to a different source or interpreter descriptor"
            )
        return state
    output.mkdir(parents=True, exist_ok=True)
    env = _env(output)
    source = output / "index-source"
    _copy(root, source)
    version = descriptor["major_minor"]
    pyrefly_config = {
        "python-version": version,
        "python-interpreter-path": str(interpreter),
        "search-path": ["."],
    }
    pyrefly_config_path = source / "pyrefly.toml"
    pyrefly_config_path.write_text(
        _pyrefly_config_text(version, interpreter), encoding="utf-8"
    )
    (output / "index-environment-descriptor.json").write_text(
        json.dumps(descriptor, indent=2), encoding="utf-8"
    )
    state: dict[str, Any] = {
        "source_root": str(root.resolve()),
        "descriptor_digest": descriptor.get("digest"),
        "environment_status": "unverified",
        "environment_reason": "stdlib and dependency resolution not independently verified",
        "pyrefly_config": pyrefly_config,
        "pyrefly_config_path": str(pyrefly_config_path),
        "indexes": {},
        "producer_provenance": {"pyrefly-scip": {"producer": "pyrefly"}},
    }
    commands = {
        "pyrefly-scip": [
            "pyrefly",
            "check",
            "--config",
            str(pyrefly_config_path),
            "--report-scip",
            str(output / "pyrefly-scip.scip"),
            "--python-interpreter-path",
            str(interpreter),
            "--python-version",
            version,
            str(source),
        ],
    }
    for name, argv in commands.items():
        result = _command(argv, source, env)
        result.update(
            environment_status=state["environment_status"],
            environment_reason=state["environment_reason"],
        )
        index = output / (name + ".scip")
        if index.is_file():
            result.update(
                index=str(index),
                index_sha256=_sha(index),
                index_bytes=index.stat().st_size,
            )
            # Pyrefly can emit an index despite diagnostics; preserve the error.
        state["indexes"][name] = result
    for name, index_result in state["indexes"].items():
        index_result["producer"] = "pyrefly"
        index_result["producer_provenance"] = state["producer_provenance"][name]
    pyrefly_status = state["indexes"]["pyrefly-scip"]["environment_status"]
    comparison_status = "unverified"
    comparison_reason = (
        "stdlib and dependency symbol resolution have not been independently verified"
    )
    state["environment_status"] = comparison_status
    state["environment_reason"] = comparison_reason
    state["environment_comparison"] = {
        "status": comparison_status,
        "reason": comparison_reason,
        "pyrefly_scip": pyrefly_status,
    }
    for index_result in state["indexes"].values():
        index_result["environment_comparison"] = state["environment_comparison"]
    zoekt_index = output / "zoekt-index"
    zoekt_index.mkdir(parents=True, exist_ok=True)
    zoekt_indexer = "C:/Program Files/Go/bin/zoekt-index.exe"
    zoekt_index_result = _command(
        [zoekt_indexer, "-index", str(zoekt_index), str(source)], source, env
    )
    if zoekt_index_result["status"] == "available":
        zoekt_index_result["index_files"] = {
            path.relative_to(zoekt_index).as_posix(): _sha(path)
            for path in sorted(zoekt_index.rglob("*"))
            if path.is_file()
        }
    state["zoekt"] = {
        "status": zoekt_index_result["status"],
        "index": str(zoekt_index),
        "command": zoekt_index_result,
        "provenance": {
            "index_root": str(source),
            "index_location": str(zoekt_index),
            "tool": zoekt_indexer,
        },
    }
    if tier == "fixture":
        repo = output / "repowise-source"
        _copy(root, repo)
        flags = [
            "--yes",
            "--mode",
            "fast",
            "--no-prose",
            "--no-editor-setup",
            "--no-hook",
            "--no-agents",
            "--no-codex",
            "--no-distill-hook",
            "--no-save-key",
            "--no-workspace",
            "--no-seed",
            "--no-cost-tracking",
        ]
        state["repowise"] = _command(["repowise", "init", str(repo), *flags], repo, env)
    else:
        state["repowise"] = {
            "status": "unavailable",
            "error": "medium indexing is not authorized; no exact matching existing index was provided",
        }
    state_path.write_text(json.dumps(state, indent=2), encoding="utf-8")
    return state


def _measure(
    argv: list[str], cwd: Path, env: dict[str, str], descriptor: dict[str, Any]
) -> dict[str, Any]:
    from .python_tool_measure import measure_command

    return measure_command(
        argv,
        cwd,
        env=env,
        tooling_python=descriptor.get("tooling_interpreter"),
        samples=5,
    )


def _consumer(
    index: dict[str, Any],
    root: Path,
    query: dict[str, Any],
    bindings: Path,
    descriptor: dict[str, Any],
    output: Path,
) -> dict[str, Any]:
    environment_status = index.get("environment_status", "unverified")
    environment_reason = index.get("environment_reason")
    producer = index.get("producer")
    producer_provenance = index.get("producer_provenance", {})
    environment_provenance = {
        "environment_status": environment_status,
        "environment_reason": environment_reason,
        "environment_comparison": index.get("environment_comparison"),
        "producer": producer,
        "producer_provenance": producer_provenance,
    }
    tooling = descriptor.get("tooling_interpreter")
    if not tooling or not index.get("index"):
        return _result(
            "unavailable",
            "tooling interpreter or successfully generated index unavailable",
            raw=index,
            environment_status=environment_status,
            provenance=environment_provenance,
        )
    from .python_tool_measure import measure_jsonl

    script = Path(__file__).with_name("scip_consumer.py")
    argv = [
        str(tooling),
        "-c",
        "import runpy, sys; runpy.run_path(sys.argv.pop(1), run_name='__main__')",
        str(script),
        "--scip-bindings",
        str(bindings.resolve()),
    ]
    definition = query["definition"]
    compact_descriptor = {
        key: descriptor[key]
        for key in ("digest", "major_minor", "condition")
        if key in descriptor
    }
    compact_descriptor["interpreter"] = descriptor.get(
        "interpreter", descriptor.get("executable")
    )
    load_request = {
        "op": "load",
        "index": index["index"],
        "source_root": str(root),
        "descriptor": compact_descriptor,
    }
    requests = [
        load_request,
        {
            "op": "references",
            "path": definition["path"],
            "line": definition["line"],
            "column": definition["column"],
        },
    ]
    env = _env(output)
    try:
        proc = subprocess.run(
            argv,
            cwd=output,
            env=env,
            input="".join(json.dumps(r) + "\n" for r in requests),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return _result(
            "unavailable",
            str(exc),
            invocation=argv,
            raw=index,
            environment_status=environment_status,
            provenance=environment_provenance,
        )
    responses = _json(proc.stdout)
    raw = {
        "stdout": proc.stdout,
        "stderr": proc.stderr,
        "returncode": proc.returncode,
        "responses": responses,
        "index": index,
    }
    if proc.returncode or not isinstance(responses, list) or len(responses) != 2:
        return _result(
            "error",
            "SCIP consumer failed or returned malformed responses",
            invocation=argv,
            raw=raw,
            environment_status=environment_status,
            provenance=environment_provenance,
        )
    response = responses[-1]
    if response.get("status") != "ok":
        return _result(
            "ambiguous"
            if response.get("error", {}).get("code") == "ambiguous_definition"
            else "error",
            str(response.get("error")),
            invocation=argv,
            raw=raw,
            environment_status=environment_status,
            provenance=environment_provenance,
        )
    load_response = responses[0] if isinstance(responses[0], dict) else {}
    indexed = load_response.get("document_count")
    source_files = sum(
        1
        for path in root.rglob("*.py")
        if path.is_file() and "__pycache__" not in path.parts
    )
    coverage_complete = isinstance(indexed, int) and indexed >= source_files
    if coverage_complete:
        reason = "SCIP non-definition occurrences are references, not native call edges"
    else:
        reason = f"SCIP index covers {indexed} of {source_files} Python source files"
    refs = []
    definitions = []
    for item in response.get("occurrences", []):
        span = item["range"]
        occurrence = {
            "path": item["path"],
            "line": span["start"]["line"],
            "column": span["start"]["column"],
            "end_line": span["end"]["line"],
            "end_column": span["end"]["column"],
            "symbol": item["symbol"],
            "symbol_roles": item["symbol_roles"],
        }
        if item["symbol_roles"] & 1:
            definitions.append(occurrence)
        else:
            refs.append(occurrence)
    end_to_end_measurement = measure_jsonl(
        argv, output, requests, env=env, tooling_python=tooling, samples=5
    )
    index_loading_measurement = measure_jsonl(
        argv, output, requests[:1], env=env, tooling_python=tooling, samples=5
    )
    return _result(
        "available",
        reason,
        complete=coverage_complete,
        references=refs,
        definitions=definitions,
        raw=raw,
        invocation=argv,
        index_document_count=indexed,
        source_python_files=source_files,
        environment_status=environment_status,
        provenance={**environment_provenance, "consumer": response},
        measurement=end_to_end_measurement,
        index_loading_measurement=index_loading_measurement,
    )


# pyrefly: ignore[missing-attribute]
def _ast_anchor(root: Path, path: str, node: ast.AST) -> dict[str, Any]:
    lines = (root / path).read_text(encoding="utf-8").splitlines()
    line = node.lineno
    end_line = node.end_lineno or line
    start = len(lines[line - 1].encode("utf-8")[: node.col_offset].decode("utf-8"))
    end_offset = node.end_col_offset or node.col_offset
    end = len(lines[end_line - 1].encode("utf-8")[:end_offset].decode("utf-8"))
    return {
        "path": path,
        "line": line,
        "column": start + 1,
        "end_line": end_line,
        "end_column": end + 1,
    }


def _definition_anchor(
    root: Path, path: str, name: str, line: int | None = None
) -> dict[str, Any] | None:
    try:
        source = (root / path).read_text(encoding="utf-8")
        # pyrefly: ignore[missing-attribute]
        tree = ast.parse(source)
        nodes = [
            node
            # pyrefly: ignore[missing-attribute]
            for node in ast.walk(tree)
            # pyrefly: ignore[missing-attribute]
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
            and node.name == name
            and (line is None or node.lineno == line)
        ]
        if len(nodes) != 1:
            return None
        node = nodes[0]
        start = source.splitlines()[node.lineno - 1]
        # pyrefly: ignore[missing-attribute]
        keyword = "class" if isinstance(node, ast.ClassDef) else "def"
        offset = start.find(name, start.find(keyword) + len(keyword))
        if offset < 0:
            return None
        return {
            "path": path,
            "line": node.lineno,
            "column": offset + 1,
            "end_line": node.lineno,
            "end_column": offset + len(name) + 1,
        }
    except (OSError, UnicodeError, SyntaxError, IndexError):
        return None


# pyrefly: ignore[missing-attribute]
def _call_name(node: ast.Call) -> str:
    func = node.func
    # pyrefly: ignore[missing-attribute]
    while isinstance(func, ast.Call):
        func = func.func
    # pyrefly: ignore[missing-attribute]
    if isinstance(func, (ast.Name, ast.Attribute)):
        # pyrefly: ignore[missing-attribute]
        return func.id if isinstance(func, ast.Name) else func.attr
    return ""


def _call_anchor(
    root: Path, path: str, line: int, text: str = "", target_name: str = ""
) -> dict[str, Any] | None:
    try:
        source = (root / path).read_text(encoding="utf-8")
        # pyrefly: ignore[missing-attribute]
        tree = ast.parse(source)
        calls = [
            node
            # pyrefly: ignore[missing-attribute]
            for node in ast.walk(tree)
            # pyrefly: ignore[missing-attribute]
            if isinstance(node, ast.Call)
            and node.lineno <= line <= (node.end_lineno or node.lineno)
        ]
        expected = ""
        if text:
            match = re.search(r"([A-Za-z_]\w*)\s*\(", text)
            expected = match.group(1) if match else ""
        if expected:
            calls = [node for node in calls if _call_name(node) == expected]
        elif target_name:
            calls = [node for node in calls if _call_name(node) == target_name]
        if len(calls) != 1:
            return None
        return _ast_anchor(root, path, calls[0])
    except (OSError, UnicodeError, SyntaxError):
        return None


def _hierarchy_edges(
    root: Path, query: dict[str, Any], raw: Any
) -> tuple[list[dict[str, Any]], bool, str]:
    """Normalize native LSP call-hierarchy records, requiring exact AST call spans."""
    if not isinstance(raw, dict):
        return [], False, "call-hierarchy response is not an object"
    result = raw
    for wrapper in ("result", "callHierarchy", "call_hierarchy", "data"):
        if isinstance(result, dict) and isinstance(result.get(wrapper), dict):
            result = result[wrapper]
        else:
            break
    incoming = next(
        (
            result[key]
            for key in ("incomingCalls", "incoming_calls", "incoming", "callers")
            if isinstance(result.get(key), list)
        ),
        None,
    )
    outgoing = next(
        (
            result[key]
            for key in ("outgoingCalls", "outgoing_calls", "outgoing", "callees")
            if isinstance(result.get(key), list)
        ),
        None,
    )
    if incoming is None and outgoing is None:
        return (
            [],
            False,
            "native response does not expose incoming/outgoing call arrays",
        )
    callee = query["definition"]
    edges: list[dict[str, Any]] = []
    complete = (
        incoming is not None
        and outgoing is not None
        and result.get("complete") is not False
        and not bool(result.get("isIncomplete", result.get("incomplete", False)))
    )
    for direction, calls in (
        # pyrefly: ignore[implicit-any-empty-container]
        ("incoming", incoming or []),
        # pyrefly: ignore[implicit-any-empty-container]
        ("outgoing", outgoing or []),
    ):
        for call in calls:
            if not isinstance(call, dict):
                complete = False
                continue
            item = call.get("from" if direction == "incoming" else "to")
            if not isinstance(item, dict):
                complete = False
                continue
            item_location = dict(item)
            item_location["range"] = item.get("selectionRange", item.get("range"))
            other = (
                _lsp_location(root, item_location)
                if item_location.get("range")
                else None
            )
            symbol_name = str(item.get("name", "")).rsplit(".", 1)[-1]
            if other:
                other_def = _definition_anchor(
                    root, other["path"], symbol_name, other["line"]
                )
                if other_def != other:
                    other_def = None
            else:
                other_def = None
            site_ranges = call.get("fromRanges", call.get("from_ranges"))
            if not other_def or not isinstance(site_ranges, list) or not site_ranges:
                complete = False
                continue
            for span in site_ranges:
                site_uri = (
                    item.get("uri")
                    if direction == "incoming"
                    else (root / callee["path"]).as_uri()
                )
                native_site = _lsp_location(root, {"uri": site_uri, "range": span})
                site = _call_for_location(root, native_site) if native_site else None
                if not site:
                    complete = False
                    continue
                edge = (
                    {"caller": other_def, "callee": callee, "site": site}
                    if direction == "incoming"
                    else {"caller": callee, "callee": other_def, "site": site}
                )
                edges.append(edge)
    reason = (
        ""
        if complete
        else "some native call-hierarchy records lacked source-verifiable complete ranges"
    )
    return edges, complete, reason


def _hierarchy_response(
    root: Path, query: dict[str, Any], raw: Any, command: dict[str, Any]
) -> tuple[list[dict[str, Any]], bool, str]:
    if command["status"] != "available":
        reason = (
            command.get("stderr", "").strip()
            or command.get("error")
            or "native call-hierarchy command failed"
        )
        return [], False, reason
    return _hierarchy_edges(root, query, raw)


def _call_for_location(root: Path, location: dict[str, Any]) -> dict[str, Any] | None:
    """Map a native call-site position onto one exact Python Call expression."""
    path = location.get("path")
    if not isinstance(path, str):
        return None
    try:
        # pyrefly: ignore[missing-attribute]
        tree = ast.parse((root / path).read_text(encoding="utf-8"))
        line, column = location["line"], location["column"]
        finish = (location.get("end_line", line), location.get("end_column", column))
        candidates = []
        # pyrefly: ignore[missing-attribute]
        for node in ast.walk(tree):
            # pyrefly: ignore[missing-attribute]
            if not isinstance(node, ast.Call):
                continue
            anchor = _ast_anchor(root, path, node)
            start = (anchor["line"], anchor["column"])
            end = (anchor["end_line"], anchor["end_column"])
            if start <= (line, column) <= end and start <= finish <= end:
                candidates.append(
                    (anchor, (end[0] - start[0]) * 100000 + end[1] - start[1])
                )
        if candidates:
            return min(candidates, key=lambda item: item[1])[0]
    except (OSError, UnicodeError, SyntaxError, KeyError, ValueError):
        return None
    return None


def _repo_references(
    root: Path, payload: Any, fallback_complete: bool | None = None
) -> tuple[list[dict[str, Any]], bool, str]:
    refs: list[dict[str, Any]] = []
    explicit_complete: bool | None = None
    reported_reason: str | None = None

    def visit(value: Any) -> None:
        nonlocal explicit_complete, reported_reason
        if isinstance(value, list):
            for item in value:
                visit(item)
        elif isinstance(value, dict):
            if isinstance(value.get("reason"), str):
                reported_reason = value["reason"]
            elif isinstance(value.get("degradation"), str):
                reported_reason = value["degradation"]
            if isinstance(value.get("complete"), bool):
                explicit_complete = value["complete"]
            location = _lsp_location(root, value)
            if location and not (root / location["path"]).is_file():
                relative = _repo_path(root, location["path"])
                location = {**location, "path": relative} if relative else None
            if location:
                refs.append(location)
            elif isinstance(value.get("path", value.get("file")), str) and all(
                isinstance(value.get(key), int)
                for key in ("line", "column", "end_line", "end_column")
            ):
                path = _repo_path(root, value.get("path", value.get("file")))
                if path:
                    refs.append(
                        {
                            key: value[key]
                            for key in ("line", "column", "end_line", "end_column")
                        }
                        | {"path": path}
                    )
            else:
                for key, item in value.items():
                    if key not in ("complete", "reason", "degraded", "degradation"):
                        visit(item)

    visit(payload)
    complete = (
        explicit_complete
        if explicit_complete is not None
        else fallback_complete is True
    )
    reason = (
        ""
        if complete
        else reported_reason or "RepoWise references completeness was absent or false"
    )
    return refs, complete, reason


def _repo_path(root: Path, value: Any) -> str | None:
    if not isinstance(value, str) or not value:
        return None
    normalized = value.replace("\\", "/")
    path = Path(normalized)
    if path.is_absolute():
        try:
            return path.resolve().relative_to(root.resolve()).as_posix()
        except ValueError:
            pass
    parts = path.parts
    for index in range(len(parts)):
        candidate = (root / Path(*parts[index:])).resolve()
        try:
            relative = candidate.relative_to(root.resolve()).as_posix()
        except ValueError:
            continue
        if candidate.is_file():
            return relative
    return None


def _repo_target(
    parsed: Any, query: dict[str, Any], root: Path
) -> dict[str, Any] | None:
    targets = parsed.get("targets") if isinstance(parsed, dict) else None
    if not isinstance(targets, dict):
        return None
    wanted = query["symbol"].rsplit(".", 1)[-1]
    wanted_path = query["definition"]["path"]
    for key, value in targets.items():
        if not isinstance(value, dict):
            continue
        docs = value.get("docs", {})
        file_path = (
            _repo_path(root, docs.get("file_path")) if isinstance(docs, dict) else None
        )
        key_path, _, key_symbol = str(key).rpartition("::")
        key_match = (
            _repo_path(root, key_path) == wanted_path
            and key_symbol.rsplit(".", 1)[-1] == wanted
        )
        if key_match or (
            file_path == wanted_path
            and isinstance(docs, dict)
            and docs.get("name") == wanted
        ):
            result = dict(value)
            if isinstance(parsed, dict):
                for field in ("complete", "degraded", "degradation", "reason"):
                    if field not in result and field in parsed:
                        result[field] = parsed[field]
            return result
    return None


def _repo_edges(
    root: Path, query: dict[str, Any], target: dict[str, Any] | None
) -> tuple[list[dict[str, Any]], bool, str]:
    if target is None:
        return [], False, "RepoWise payload did not contain the requested target"
    caller_payload = target.get("callers")
    if isinstance(caller_payload, dict):
        callers = caller_payload.get("items", caller_payload.get("callers", []))
        reported_complete = caller_payload.get("complete", target.get("complete"))
        caller_reason = caller_payload.get("reason") or caller_payload.get(
            "degradation"
        )
    else:
        callers = caller_payload
        reported_complete = target.get("complete")
        caller_reason = None
    if not isinstance(callers, list):
        return [], False, "RepoWise target did not expose caller records"
    edges: list[dict[str, Any]] = []
    complete = reported_complete is True and not bool(target.get("degraded", False))
    for caller in callers:
        if not isinstance(caller, dict) or caller.get("edge_type") != "calls":
            complete = False
            continue
        caller_path = _repo_path(root, caller.get("file"))
        if (
            not caller_path
            or not isinstance(caller.get("line"), int)
            or not isinstance(caller.get("call_line"), int)
        ):
            complete = False
            continue
        caller_name = str(
            caller.get("name") or caller.get("symbol_id", "").split("::")[-1]
        )
        caller_def = _definition_anchor(root, caller_path, caller_name, caller["line"])
        site = _call_anchor(
            root,
            caller_path,
            caller["call_line"],
            str(caller.get("text", "")),
            query["symbol"].rsplit(".", 1)[-1],
        )
        if not caller_def or not site:
            complete = False
            continue
        edges.append(
            {"caller": caller_def, "callee": query["definition"], "site": site}
        )
    reason = (
        ""
        if complete
        else str(
            caller_reason
            or target.get("degradation")
            or target.get("reason")
            or "RepoWise completeness was absent/false or some caller anchors could not be source-verified"
        )
    )
    return edges, complete, reason


def _codemap_dependency_metadata(raw: Any) -> tuple[list[str] | None, Any]:
    """Extract only explicit native coverage dependency metadata; unknown stays unknown."""
    dependencies: set[str] = set()
    metadata: dict[str, Any] = {}

    def visit(value: Any) -> None:
        if isinstance(value, list):
            for item in value:
                visit(item)
        elif isinstance(value, dict):
            for key, item in value.items():
                lowered = str(key).casefold()
                if "coverage" in lowered or "depend" in lowered:
                    metadata[key] = item
                if lowered in {
                    "tool",
                    "provider",
                    "producer",
                    "dependency",
                    "dependencies",
                    "coverage_tool",
                }:
                    values = item if isinstance(item, list) else [item]
                    for value_item in values:
                        if (
                            isinstance(value_item, str)
                            and "ast-grep" in value_item.casefold()
                        ):
                            dependencies.add("ast-grep")
                visit(item)

    visit(raw)
    return (sorted(dependencies) if dependencies else None), metadata


_TREE_SCRIPT = r"""import importlib.metadata as metadata, json, pathlib, sys
versions = {}
for name in ("tree-sitter", "tree-sitter-python", "ijson"):
 try: versions[name] = metadata.version(name)
 except metadata.PackageNotFoundError: versions[name] = None
try:
 from tree_sitter import Language, Parser
 import tree_sitter_python
 parser = Parser(Language(tree_sitter_python.language()))
except Exception as e:
 print(json.dumps({"error": str(e), "versions": versions})); sys.exit(2)
root = pathlib.Path(sys.argv[1]); target = sys.argv[2].encode(); out = []
for path in root.rglob("*.py"):
 data = path.read_bytes(); tree = parser.parse(data); stack = [tree.root_node]
 while stack:
  n = stack.pop()
  if n.type == "identifier" and data[n.start_byte:n.end_byte] == target:
   out.append({"path": path.relative_to(root).as_posix(), "line": n.start_point.row + 1, "column": n.start_point.column + 1, "end_line": n.end_point.row + 1, "end_column": n.end_point.column + 1})
  stack.extend(reversed(n.children))
print(json.dumps({"references": out, "versions": versions, "executable": sys.executable}))
"""


def _terminal_identifier(symbol: str) -> str:
    return symbol.rsplit(".", 1)[-1]


def _ast_grep(root: Path, symbol: str, query_dir: Path) -> dict[str, Any]:
    """Measure syntax candidates against an existing source snapshot."""
    identifier = _terminal_identifier(symbol)
    query_dir.mkdir(parents=True, exist_ok=True)
    rule = {
        "id": "python-symbol",
        "language": "Python",
        "rule": {"kind": "identifier", "regex": "^" + re.escape(identifier) + "$"},
    }
    rule_path = query_dir / "ast-rule.json"
    rule_path.write_text(json.dumps(rule), encoding="utf-8")
    argv = ["ast-grep", "scan", "--rule", str(rule_path), "--json=stream", str(root)]
    ast_results = [_run("ast-grep", argv, root, cpu_limit_percent=10) for _ in range(5)]
    first = ast_results[0]
    candidates = (
        [_source_verify(e, root).model_dump() for e in _extract(first.raw)]
        if first.status == "available"
        else []
    )
    samples = [
        {
            "status": item.status,
            "elapsed_seconds": item.duration_seconds,
            "stdout": item.raw.get("stdout", "") if isinstance(item.raw, dict) else "",
            "stderr": item.raw.get("stderr", "") if isinstance(item.raw, dict) else "",
            "returncode": item.raw.get("returncode")
            if isinstance(item.raw, dict)
            else None,
            "error": item.error,
            "memory": {
                "status": "unavailable",
                "reason": "CPU-capped process runner does not expose concurrent process-tree sampling",
            },
        }
        for item in ast_results
    ]
    elapsed = [
        item["elapsed_seconds"] for item in samples if item["status"] == "available"
    ]
    measurement = {
        "command": argv,
        "cwd": str(root),
        "cold": {
            "status": "available" if len(elapsed) == len(samples) else "incomplete",
            "samples": samples,
            "median_elapsed_seconds": statistics.median(elapsed) if elapsed else None,
        },
        "warm": {
            "status": "unsupported",
            "reason": "CLI-only ast-grep operation",
            # pyrefly: ignore[implicit-any-empty-container]
            "samples": [],
            "median_elapsed_seconds": None,
        },
        "cold_definition": "five fresh capped processes; filesystem cache not flushed",
    }
    return _result(
        first.status,
        "syntactic identifier candidates, not resolved references",
        raw=first.model_dump(),
        invocation=argv,
        references=[x for x in candidates if x.get("verified")],
        provenance={
            "kind": "syntax",
            "cpu_limit_percent": 10,
            "symbol": symbol,
            "search_identifier": identifier,
        },
        measurement=measurement,
    )


def _zoekt(
    root: Path,
    symbol: str,
    output: Path,
    descriptor: dict[str, Any],
    index: dict[str, Any],
) -> dict[str, Any]:
    """Measure lexical candidates using an existing Zoekt index."""
    identifier = _terminal_identifier(symbol)
    argv = [
        "C:/Program Files/Go/bin/zoekt.exe",
        "-jsonl",
        "-index_dir",
        index["index"],
        identifier,
    ]
    provenance = {
        "tool": "Zoekt",
        "index_status": index["status"],
        "evidence_kind": "lexical",
        "symbol": symbol,
        "search_identifier": identifier,
    }
    if index["status"] != "available":
        return _result(
            "unavailable",
            "Zoekt index build did not complete",
            raw=index,
            invocation=argv,
            provenance=provenance,
        )
    env = _env(output)
    command = _command(argv, root, env)
    parsed = _json(command.get("stdout", ""))
    lexical = _zoekt_evidence(parsed, root) if command["status"] == "available" else []
    provenance["index_location"] = index["index"]
    return _result(
        command["status"],
        "lexical index search; never a semantic reference or call edge",
        raw={"command": command, "parsed": parsed, "index": index},
        invocation=argv,
        evidence=lexical,
        provenance=provenance,
        measurement=_measure(argv, root, env, descriptor)
        if command["status"] == "available"
        else None,
    )


def _tree_sitter(
    root: Path, symbol: str, output: Path, descriptor: dict[str, Any]
) -> dict[str, Any]:
    """Run syntax candidates in the isolated tooling environment, not the analyzed interpreter."""
    tooling = descriptor.get("tooling_interpreter")
    identifier = _terminal_identifier(symbol)
    provenance = {
        "grammar": "tree_sitter_python",
        "kind": "syntax",
        "interpreter": tooling,
        "symbol": symbol,
        "search_identifier": identifier,
    }
    if not tooling:
        return _result(
            "unavailable", "tooling interpreter unavailable", provenance=provenance
        )
    env = _env(output)
    argv = [str(tooling), "-c", _TREE_SCRIPT, str(root), identifier]
    command = _command(argv, root, env)
    parsed = _json(command.get("stdout", ""))
    if isinstance(parsed, dict):
        provenance["versions"] = parsed.get("versions")
        provenance["executable"] = parsed.get("executable")
    status = command["status"]
    if status == "available" and (
        not isinstance(parsed, dict) or not isinstance(parsed.get("references"), list)
    ):
        status = "error"
    reason = "syntax candidates only; columns are UTF-8 byte offsets"
    if status != "available":
        reason = (
            (parsed.get("error") if isinstance(parsed, dict) else None)
            or command.get("error")
            or command.get("stderr")
            or "malformed tree-sitter output"
        )
    return _result(
        status,
        reason,
        references=parsed["references"] if status == "available" else [],
        raw=command,
        invocation=argv,
        provenance=provenance,
        measurement=_measure(argv, root, env, descriptor)
        if status == "available"
        else None,
    )


def run_operations(
    root: Path,
    # pyrefly: ignore[implicit-any-type-argument]
    query: dict,
    output: Path,
    interpreter: Path,
    # pyrefly: ignore[implicit-any-type-argument]
    descriptor: dict,
    scip_bindings: Path,
    tier: str,
# pyrefly: ignore[implicit-any-type-argument]
) -> dict[str, dict]:
    root, output, interpreter = root.resolve(), output.resolve(), interpreter.resolve()
    state = _setup(root, output, interpreter, descriptor, tier)
    env = _env(output)
    analysis_root = output / "index-source"
    definition, symbol = query["definition"], query["symbol"]
    # pyrefly: ignore[implicit-any-type-argument]
    results: dict[str, dict] = {}
    query_dir = output / "queries" / str(query["id"])
    query_dir.mkdir(parents=True, exist_ok=True)
    results["ast-grep.references"] = _ast_grep(analysis_root, symbol, query_dir)
    results["zoekt.find"] = _zoekt(
        analysis_root, symbol, output, descriptor, state["zoekt"]
    )
    codemap_argv = ["codemap", "find", symbol]
    codemap = _command(codemap_argv, analysis_root, env)
    codemap_parsed = _json(codemap.get("stdout", ""))
    codemap_dependencies, codemap_coverage = _codemap_dependency_metadata(
        codemap_parsed
    )
    results["codemap.find"] = _result(
        codemap["status"],
        "find returns ranked candidates, not native references or edges",
        raw={"command": codemap, "parsed": codemap_parsed},
        invocation=codemap_argv,
        provenance={
            "dependencies": codemap_dependencies,
            "native_coverage_metadata": codemap_coverage,
            "dependency_status": "reported" if codemap_dependencies else "unknown",
        },
        measurement=_measure(codemap_argv, analysis_root, env, descriptor)
        if codemap["status"] == "available"
        else None,
    )
    line = (
        (analysis_root / definition["path"])
        .read_text(encoding="utf-8")
        .splitlines()[definition["line"] - 1]
    )
    column = len(line[: definition["column"] - 1].encode("utf-16-le")) // 2 + 1
    for key, subcommand in (
        ("pyrefly.references", "find-references"),
        ("pyrefly.call_hierarchy", "call-hierarchy"),
    ):
        argv = [
            "pyrefly",
            "query",
            subcommand,
            "--python-interpreter-path",
            str(interpreter),
            "--python-version",
            descriptor["major_minor"],
            str(analysis_root / definition["path"]),
            str(definition["line"]),
            str(column),
        ]
        command = _command(argv, analysis_root, env)
        raw = _json(command.get("stdout", ""))
        status = (
            command["status"]
            if command["status"] != "available" or raw is not None
            else "error"
        )
        pyrefly_environment = state["indexes"]["pyrefly-scip"]
        environment_status = pyrefly_environment.get("environment_status", "unverified")
        provenance = {
            "environment_status": environment_status,
            "environment_reason": pyrefly_environment.get("environment_reason"),
            "environment_comparison": state.get("environment_comparison"),
            "python_version": descriptor["major_minor"],
            "interpreter": str(interpreter),
        }
        if subcommand == "find-references":
            ref_payload = raw.get("result", raw) if isinstance(raw, dict) else raw
            complete = status == "available" and isinstance(ref_payload, (dict, list))
            if isinstance(ref_payload, dict):
                complete = complete and ref_payload.get("complete") is not False
                complete = complete and not bool(
                    ref_payload.get(
                        "isIncomplete", ref_payload.get("incomplete", False)
                    )
                )
            result = _result(
                status,
                "" if complete else "native references were incomplete or unavailable",
                complete=complete,
                references=_locations(analysis_root, raw)
                if status == "available"
                else [],
                raw={"command": command, "parsed": raw},
                invocation=argv,
                environment_status=environment_status,
                provenance={
                    **provenance,
                    "complete_reason": None
                    if complete
                    else "query incomplete or failed",
                },
            )
        else:
            edges, complete, reason = _hierarchy_response(
                analysis_root, query, raw, command
            )
            result = _result(
                status,
                reason or "native call hierarchy",
                complete=complete and status == "available",
                edges=edges,
                raw={"command": command, "parsed": raw},
                invocation=argv,
                environment_status=environment_status,
                provenance=provenance,
            )
            if edges or (complete and reason == ""):
                result["edge_kind"] = "native-complete"
        if status == "available":
            result["measurement"] = _measure(argv, analysis_root, env, descriptor)
        results[key] = result
    results["pyrefly-scip.references"] = _consumer(
        state["indexes"]["pyrefly-scip"], root, query, scip_bindings, descriptor, output
    )
    repo = output / "repowise-source"
    for key, include in (
        ("repowise.references", "references"),
        ("repowise.call_hierarchy", "callers"),
    ):
        if state["repowise"]["status"] != "available":
            results[key] = _result(
                "unavailable",
                "isolated RepoWise index unavailable",
                raw=state["repowise"],
            )
            continue
        argv = [
            "repowise",
            "context",
            definition["path"] + "::" + symbol,
            "--include",
            include,
            "--format",
            "json",
            "--full",
            "--no-workspace",
            "--path",
            str(repo),
        ]
        command = _command(argv, repo, env)
        parsed = _json(command.get("stdout", ""))
        target = _repo_target(parsed, query, repo)
        status = command["status"] if parsed is not None else "error"
        if include == "references":
            ref_payload = target.get("references") if target else None
            refs, complete, reason = _repo_references(
                repo, ref_payload, (target or {}).get("complete")
            )
            degradation = (target or {}).get("degradation") or (target or {}).get(
                "reason"
            )
            results[key] = _result(
                status,
                reason or "",
                complete=complete and status == "available",
                references=refs,
                raw={"command": command, "parsed": parsed, "target": target},
                invocation=argv,
                provenance={
                    "semantic_search": "excluded",
                    "model_backed_ask": "excluded",
                    "completeness": complete,
                    "complete_reason": reason or None,
                    "degradation": degradation,
                },
                measurement=_measure(argv, repo, env, descriptor)
                if status == "available"
                else None,
            )
        else:
            edges, complete, reason = _repo_edges(repo, query, target)
            result = _result(
                status,
                reason,
                complete=complete and status == "available",
                edges=edges,
                raw={"command": command, "parsed": parsed, "target": target},
                invocation=argv,
                provenance={
                    "semantic_search": "excluded",
                    "model_backed_ask": "excluded",
                    "completeness": complete,
                    "degradation": (target or {}).get("degradation")
                    or (target or {}).get("reason"),
                },
                measurement=_measure(argv, repo, env, descriptor)
                if status == "available"
                else None,
            )
            if (
                target
                and isinstance(target.get("callers"), (list, dict))
                and (edges or complete)
            ):
                result["edge_kind"] = "native-complete"
            results[key] = result
    results["tree-sitter.references"] = _tree_sitter(root, symbol, output, descriptor)
    return results
