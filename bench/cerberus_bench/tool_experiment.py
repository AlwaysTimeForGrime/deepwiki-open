"""Opt-in comparison of repository evidence tools."""

from __future__ import annotations

import ctypes
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any, Protocol

from pydantic import BaseModel, ConfigDict, Field

TOOLS = ("zoekt", "ast-grep", "codemap", "repowise")
ARMS = (
    tuple((tool,) for tool in TOOLS)
    + (TOOLS,)
    + tuple(tuple(t for t in TOOLS if t != omitted) for omitted in TOOLS)
)


class _JobCpuRateControl(ctypes.Structure):
    _fields_ = [("ControlFlags", ctypes.c_uint32), ("CpuRate", ctypes.c_uint32)]


def _job_cpu_rate_control(percent: int) -> _JobCpuRateControl:
    if not 1 <= percent <= 100:
        raise ValueError("CPU rate must be between 1 and 100 percent")
    return _JobCpuRateControl(ControlFlags=0x1 | 0x4, CpuRate=percent * 100)


class Evidence(BaseModel):
    model_config = ConfigDict(extra="allow")
    path: str | None = None
    start_line: int | None = None
    end_line: int | None = None
    source: str | None = None
    relation: str | None = None
    target: str | None = None
    rank: float | int | None = None
    score: float | None = None
    verified: bool | None = None


class ToolResult(BaseModel):
    model_config = ConfigDict(extra="allow")
    tool: str
    status: str
    coverage: str = "unknown"
    freshness: str = "unknown"
    duration_seconds: float = 0
    invocation: list[str] = Field(default_factory=list)
    evidence: list[Evidence] = Field(default_factory=list)
    raw: Any = None
    error: str | None = None
    index_revision: str | None = None
    cache_hit: bool = False
    cpu_limit_percent: int | None = None


class Adapter(Protocol):
    def __call__(
        self, query: dict[str, Any], repo: Path
    ) -> ToolResult | dict[str, Any]: ...


def _extract(raw: Any) -> list[Evidence]:
    found: list[Evidence] = []

    def visit(v: Any) -> None:
        if isinstance(v, list):
            for x in v:
                visit(x)
        elif isinstance(v, dict):
            path = v.get("path") or v.get("file") or v.get("file_path")
            span = v.get("range")
            if v.get("file") and isinstance(span, dict):
                start_pos, end_pos = span.get("start"), span.get("end")
                if (
                    isinstance(start_pos, dict)
                    and isinstance(end_pos, dict)
                    and isinstance(start_pos.get("line"), int)
                    and isinstance(end_pos.get("line"), int)
                ):
                    start_line = start_pos["line"] + 1
                    end_line = end_pos["line"] + 1
                    if end_pos.get("column") == 0 and end_line > start_line:
                        end_line -= 1
                    found.append(
                        Evidence(
                            path=str(v["file"]),
                            start_line=start_line,
                            end_line=end_line,
                        )
                    )
                    return
            start = v.get("start_line", v.get("line", v.get("start")))
            end = v.get("end_line", v.get("end", start))
            rel = {k: v[k] for k in ("source", "relation", "target") if k in v}
            if path and isinstance(start, int):
                found.append(
                    Evidence(
                        path=str(path),
                        start_line=start,
                        end_line=end if isinstance(end, int) else start,
                        rank=v.get("rank"),
                        score=v.get("score"),
                        **rel,
                    )
                )
            elif all(k in v for k in ("source", "relation", "target")):
                found.append(
                    Evidence(
                        source=str(v["source"]),
                        relation=str(v["relation"]),
                        target=str(v["target"]),
                    )
                )
            for k, x in v.items():
                if k not in ("source", "relation", "target"):
                    visit(x)

    visit(raw)
    return found


def _completed_result(
    tool: str,
    argv: list[str],
    stdout: str,
    stderr: str,
    returncode: int,
    duration: float,
    cpu_limit_percent: int | None = None,
) -> ToolResult:
    if returncode or (tool == "ast-grep" and stderr.strip()):
        return ToolResult(
            tool=tool,
            status="error",
            duration_seconds=duration,
            invocation=argv,
            raw={"stdout": stdout, "stderr": stderr, "returncode": returncode},
            error=stderr or f"exit code {returncode}",
            cpu_limit_percent=cpu_limit_percent,
        )
    try:
        raw: Any = json.loads(stdout)
    except json.JSONDecodeError:
        try:
            raw = [json.loads(line) for line in stdout.splitlines() if line.strip()]
        except json.JSONDecodeError:
            raw = stdout
    return ToolResult(
        tool=tool,
        status="available",
        duration_seconds=duration,
        invocation=argv,
        raw=raw,
        evidence=_extract(raw),
        cpu_limit_percent=cpu_limit_percent,
    )


def _run_cpu_limited(
    tool: str, argv: list[str], cwd: Path, cpu_percent: int, start: float
) -> ToolResult:
    if os.name != "nt":
        return ToolResult(
            tool=tool,
            status="unavailable",
            duration_seconds=time.perf_counter() - start,
            invocation=argv,
            error="hard CPU throttling is only implemented with Windows Job Objects",
            cpu_limit_percent=cpu_percent,
        )

    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    kernel32.SetInformationJobObject.restype = wintypes.BOOL
    kernel32.SetInformationJobObject.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
    ]
    kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
    kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

    job = kernel32.CreateJobObjectW(None, None)
    if not job:
        return ToolResult(
            tool=tool,
            status="unavailable",
            duration_seconds=time.perf_counter() - start,
            invocation=argv,
            error=f"CreateJobObjectW failed: {ctypes.get_last_error()}",
            cpu_limit_percent=cpu_percent,
        )
    rate = _job_cpu_rate_control(cpu_percent)
    configured = kernel32.SetInformationJobObject(
        job, 15, ctypes.byref(rate), ctypes.sizeof(rate)
    )
    if not configured:
        error = ctypes.get_last_error()
        kernel32.CloseHandle(job)
        return ToolResult(
            tool=tool,
            status="unavailable",
            duration_seconds=time.perf_counter() - start,
            invocation=argv,
            error=f"setting Windows Job Object CPU cap failed: {error}",
            cpu_limit_percent=cpu_percent,
        )
    process: subprocess.Popen[str] | None = None
    try:
        process = subprocess.Popen(
            argv,
            cwd=cwd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        # pyrefly: ignore[missing-attribute]
        if not kernel32.AssignProcessToJobObject(job, wintypes.HANDLE(process._handle)):
            error = ctypes.get_last_error()
            process.terminate()
            stdout, stderr = process.communicate()
            return ToolResult(
                tool=tool,
                status="unavailable",
                duration_seconds=time.perf_counter() - start,
                invocation=argv,
                raw={"stdout": stdout, "stderr": stderr},
                error=f"assigning ast-grep to the CPU-limited job failed: {error}",
                cpu_limit_percent=cpu_percent,
            )
        stdout, stderr = process.communicate()
        return _completed_result(
            tool,
            argv,
            stdout,
            stderr,
            process.returncode or 0,
            time.perf_counter() - start,
            cpu_percent,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return ToolResult(
            tool=tool,
            status="unavailable",
            duration_seconds=time.perf_counter() - start,
            invocation=argv,
            error=str(exc),
            cpu_limit_percent=cpu_percent,
        )
    finally:
        if process is not None and process.poll() is None:
            process.terminate()
            process.wait()
        kernel32.CloseHandle(job)


def _run(
    tool: str,
    argv: list[str],
    cwd: Path,
    *,
    cpu_limit_percent: int | None = None,
) -> ToolResult:
    start = time.perf_counter()
    if cpu_limit_percent is not None:
        return _run_cpu_limited(tool, argv, cwd, cpu_limit_percent, start)
    try:
        proc = subprocess.run(
            argv, cwd=cwd, capture_output=True, text=True, check=False
        )
        return _completed_result(
            tool,
            argv,
            proc.stdout,
            proc.stderr,
            proc.returncode,
            time.perf_counter() - start,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return ToolResult(
            tool=tool,
            status="unavailable",
            duration_seconds=time.perf_counter() - start,
            invocation=argv,
            error=str(exc),
        )


def default_adapters(
    index_dir: Path,
    executables: dict[str, str] | None = None,
    *,
    ast_cpu_percent: int = 10,
) -> dict[str, Adapter]:
    executables = executables or {}

    def exe(name: str) -> str:
        return executables.get(name, name)

    index_built = False
    built_revision: str | None = None

    def zoekt(q: dict[str, Any], repo: Path) -> ToolResult:
        nonlocal index_built, built_revision
        indexer = executables.get("zoekt-index") or shutil.which("zoekt-index")
        if not indexer:
            return ToolResult(
                tool="zoekt",
                status="unavailable",
                error="zoekt-index is not configured or available; no index was built",
            )
        if not index_built:
            index_dir.mkdir(parents=True, exist_ok=True)
            built = _run(
                "zoekt", [indexer, "-index_dir", str(index_dir), str(repo)], repo
            )
            if built.status != "available":
                return built
            built_revision = (
                subprocess.run(
                    ["git", "-C", str(repo), "rev-parse", "HEAD"],
                    capture_output=True,
                    text=True,
                    check=False,
                ).stdout.strip()
                or None
            )
            index_built = True
        result = _run(
            "zoekt",
            [
                exe("zoekt"),
                "-jsonl",
                "-index_dir",
                str(index_dir),
                str(q.get("query", q.get("question", ""))),
            ],
            repo,
        )
        return result.model_copy(
            update={"freshness": "current", "index_revision": built_revision}
        )

    def ast(q: dict[str, Any], repo: Path) -> ToolResult:
        language = str(q.get("language", "rust"))
        rule = q.get("ast_rule")
        if language.lower() == "python" and (q.get("ast_definition") or rule):
            if rule is None:
                rule = {
                    "kind": "function_definition",
                    "has": {
                        "field": "name",
                        "regex": "^" + re.escape(str(q["ast_definition"])) + "$",
                    },
                }
            with tempfile.TemporaryDirectory(prefix="ast-grep-rule-") as directory:
                rule_path = Path(directory) / "rule.json"
                rule_data = {"id": "python-query", "language": "Python", "rule": rule}
                rule_path.write_text(json.dumps(rule_data), encoding="utf-8")
                return _run(
                    "ast-grep",
                    [
                        exe("ast-grep"),
                        "scan",
                        "--rule",
                        str(rule_path),
                        "--json=stream",
                        str(repo),
                    ],
                    repo,
                    cpu_limit_percent=ast_cpu_percent,
                )
        return _run(
            "ast-grep",
            [
                exe("ast-grep"),
                "run",
                "--lang",
                language,
                "--pattern",
                str(q.get("pattern") or q.get("query") or q.get("question", "")),
                "--json=stream",
                str(repo),
            ],
            repo,
            cpu_limit_percent=ast_cpu_percent,
        )

    def codemap(q: dict[str, Any], repo: Path) -> ToolResult:
        find_result = _run(
            "codemap",
            [exe("codemap"), "find", str(q.get("question", q.get("query", "")))],
            repo,
        )
        targets = q.get("codemap_importers", [])
        importer_results = []
        for target in dict.fromkeys(
            t
            for t in targets
            if isinstance(t, str) and t and "/" in t and "::" not in t
        ):
            importer_results.append(
                _run("codemap", [exe("codemap"), "--importers", target], repo)
            )
        results = [find_result, *importer_results]
        failures = [r for r in results if r.status != "available"]
        evidence = [e for r in results for e in r.evidence]
        return ToolResult(
            tool="codemap",
            status="error" if failures else "available",
            coverage="partial" if failures else "unknown",
            duration_seconds=sum(r.duration_seconds for r in results),
            invocation=[arg for r in results for arg in r.invocation],
            evidence=evidence,
            raw=[r.raw for r in results],
            error="; ".join(r.error or r.status for r in failures) or None,
        )

    def repowise(q: dict[str, Any], repo: Path) -> ToolResult:
        question = str(q.get("question", ""))
        answer = _run(
            "repowise",
            [exe("repowise"), "ask", "--format", "json", "--full", question],
            repo,
        )
        symbols = q.get("repowise_context", [])
        context_results = []
        for source in dict.fromkeys(
            s for s in symbols if isinstance(s, str) and "::" in s
        ):
            context_results.append(
                _run(
                    "repowise",
                    [
                        exe("repowise"),
                        "context",
                        "--include",
                        "callers",
                        "--format",
                        "json",
                        "--full",
                        source,
                    ],
                    repo,
                )
            )
        results = [answer, *context_results]
        failures = [r for r in results if r.status != "available"]
        return ToolResult(
            tool="repowise",
            status="error" if failures else "available",
            coverage="partial" if failures else "unknown",
            duration_seconds=sum(r.duration_seconds for r in results),
            invocation=[arg for r in results for arg in r.invocation],
            evidence=[e for r in results for e in r.evidence],
            raw=[r.raw for r in results],
            error="; ".join(r.error or r.status for r in failures) or None,
        )

    # pyrefly: ignore[bad-assignment]
    return {"zoekt": zoekt, "ast-grep": ast, "codemap": codemap, "repowise": repowise}


def _source_verify(e: Evidence, repo: Path) -> Evidence:
    if not e.path or e.start_line is None:
        return e.model_copy(update={"verified": None})
    rel = Path(e.path.replace("\\", "/"))
    if rel.is_absolute():
        try:
            rel = rel.resolve().relative_to(repo)
        except ValueError:
            return e.model_copy(update={"verified": False})
    path = (repo / rel).resolve()
    try:
        path.relative_to(repo)
    except ValueError:
        return e.model_copy(update={"verified": False})
    try:
        n = len(path.read_text(encoding="utf-8").splitlines())
    except (OSError, UnicodeError):
        return e.model_copy(update={"verified": False})
    end = e.end_line or e.start_line
    return e.model_copy(
        update={
            "path": rel.as_posix(),
            "verified": e.start_line >= 1 and end >= e.start_line and end <= n,
        }
    )


def _expected_valid(query: dict[str, Any], repo: Path, revision_match: bool) -> bool:
    if not revision_match:
        return False
    for ev in query.get("expected_evidence", []):
        if ev.get("type") != "span":
            continue
        try:
            p = (repo / ev["path"]).resolve()
            p.relative_to(repo)
            n = len(p.read_text(encoding="utf-8").splitlines())
            if (
                ev["start_line"] < 1
                or ev["end_line"] < ev["start_line"]
                or ev["end_line"] > n
            ):
                return False
        except (OSError, ValueError, KeyError, TypeError):
            return False
    return True


def run_experiment(
    repo: str | Path,
    queries: str | Path,
    output: str | Path,
    *,
    adapters: dict[str, Adapter] | None = None,
    executables: dict[str, str] | None = None,
    ast_cpu_percent: int = 10,
) -> dict[str, Any]:
    repo = Path(repo).resolve()
    query_path = Path(queries).resolve()
    output = Path(output).resolve()
    if not repo.is_dir():
        raise ValueError(f"repository is not a directory: {repo}")
    try:
        output.relative_to(repo)
    except ValueError:
        pass
    else:
        raise ValueError("output must not be inside the source repository")
    try:
        output.relative_to(Path(tempfile.gettempdir()).resolve())
    except ValueError as exc:
        raise ValueError("output must be under the system temporary directory") from exc
    dataset = json.loads(query_path.read_text(encoding="utf-8"))
    records = dataset.get("queries") if isinstance(dataset, dict) else dataset
    expected_revision = (
        dataset.get("source_revision") if isinstance(dataset, dict) else None
    )
    if not isinstance(records, list):
        raise ValueError(  # noqa: TRY004 - callers translate ValueError into a CLI error
            "query dataset must be a JSON list or contain a queries list"
        )
    if not 1 <= ast_cpu_percent <= 100:
        raise ValueError("ast_cpu_percent must be between 1 and 100")
    adapters_injected = adapters is not None
    adapters = (
        adapters
        if adapters_injected
        else default_adapters(
            output / "indexes", executables, ast_cpu_percent=ast_cpu_percent
        )
    )
    tool_versions: dict[str, str] = {}
    if not adapters_injected:
        for tool in TOOLS:
            executable = (executables or {}).get(tool, tool)
            try:
                version = subprocess.run(
                    [executable, "--version"],
                    capture_output=True,
                    text=True,
                    timeout=10,
                    check=False,
                )
                text = (version.stdout or version.stderr).strip()
                tool_versions[tool] = text.splitlines()[0] if text else "unknown"
            except (OSError, subprocess.SubprocessError):
                tool_versions[tool] = "unavailable"
    revision = "unknown"
    try:
        revision = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pass
    revision_match = not expected_revision or expected_revision == revision
    inventory = sorted(
        p.relative_to(repo).as_posix()
        for p in repo.rglob("*")
        if p.is_file() and ".git" not in p.parts
    )
    result_cache: dict[tuple[str, str, str], ToolResult] = {}
    cache_hits = 0
    tool_executions = {tool: 0 for tool in TOOLS}
    arms = []
    for arm in ARMS:
        entries = []
        for i, q in enumerate(records):
            if not isinstance(q, dict):
                continue
            invocation_query = {
                key: value
                # pyrefly: ignore[internal-error]
                for key, value in q.items()
                if key not in {"id", "track", "expected_evidence"}
            }
            query_key = hashlib.sha256(
                json.dumps(
                    invocation_query,
                    ensure_ascii=False,
                    sort_keys=True,
                    separators=(",", ":"),
                ).encode()
            ).hexdigest()
            results = []
            for tool in arm:
                cache_key = (tool, revision, query_key)
                result = result_cache.get(cache_key)
                cache_hit = result is not None
                if cache_hit:
                    cache_hits += 1
                else:
                    try:
                        result = (
                            # pyrefly: ignore[internal-error]
                            adapters[tool](q, repo)
                            if tool in adapters  # pyrefly: ignore[internal-error]
                            else ToolResult(  # pyrefly: ignore[internal-error]
                                tool=tool,  # pyrefly: ignore[internal-error]
                                status="unavailable",
                                error="adapter not configured",
                            )
                        )
                        if isinstance(result, dict):
                            result = ToolResult(tool=tool, **result)
                        if result.tool != tool:
                            result = result.model_copy(update={"tool": tool})
                        result = result.model_copy(
                            update={
                                "evidence": [
                                    _source_verify(e, repo) for e in result.evidence
                                ]
                            }
                        )
                    except Exception as exc:  # noqa: BLE001 - one tool must not abort the run
                        result = ToolResult(
                            tool=tool,
                            status="error",
                            error=f"{type(exc).__name__}: {exc}",
                        )
                    result_cache[cache_key] = result
                    tool_executions[tool] += 1
                result = result.model_copy(update={"cache_hit": cache_hit})
                results.append(result.model_dump(mode="json"))
            entries.append(
                {
                    "id": str(q.get("id", f"q-{i + 1:04d}")),
                    "track": q.get("track"),
                    "question": q.get("question", q.get("query")),
                    "expected_evidence": q.get("expected_evidence", []),
                    "anchors_valid": _expected_valid(q, repo, revision_match),
                    "results": results,
                }
            )
        arms.append({"name": "+".join(arm), "tools": list(arm), "queries": entries})
    output.mkdir(parents=True, exist_ok=True)
    query_digest = hashlib.sha256(
        json.dumps(
            dataset, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode()
    ).hexdigest()
    for arm_record in arms:
        span_hits = span_retrieved = span_expected = 0
        relation_hits = relation_retrieved = relation_expected = 0
        reciprocal_ranks: list[float] = []
        status_counts: dict[str, int] = {}
        track_counts: dict[str, dict[str, Any]] = {}
        for item in arm_record["queries"]:
            # pyrefly: ignore[bad-index, not-iterable]
            for result in item["results"]:
                # pyrefly: ignore[bad-index]
                status_counts[result["status"]] = (
                    # pyrefly: ignore[bad-index]
                    status_counts.get(result["status"], 0) + 1
                )
            # pyrefly: ignore[bad-index]
            if not item["anchors_valid"]:
                continue
            # pyrefly: ignore[bad-index]
            track = str(item["track"])
            counts = track_counts.setdefault(
                track,
                {
                    "span_hits": 0,
                    "span_retrieved": 0,
                    "span_expected": 0,
                    "relation_hits": 0,
                    "relation_retrieved": 0,
                    "relation_expected": 0,
                    "reciprocal_ranks": [],
                },
            )
            # pyrefly: ignore[bad-index]
            expected = item["expected_evidence"]
            gold_spans = {
                # pyrefly: ignore[missing-attribute]
                (e.get("path"), e.get("start_line"), e.get("end_line"))
                # pyrefly: ignore[not-iterable]
                for e in expected
                # pyrefly: ignore[missing-attribute]
                if e.get("type") == "span"
            }
            gold_relations = {
                # pyrefly: ignore[missing-attribute]
                (e.get("source"), e.get("relation"), e.get("target"))
                # pyrefly: ignore[not-iterable]
                for e in expected
                # pyrefly: ignore[missing-attribute]
                if e.get("type") == "relation"
            }
            got_spans: list[tuple[str | None, int | None, int | None]] = []
            got_relations: set[tuple[str | None, str | None, str | None]] = set()
            # pyrefly: ignore[bad-index, not-iterable]
            for result in item["results"]:
                # pyrefly: ignore[bad-index]
                for evidence in result["evidence"]:
                    if (
                        evidence.get("path")
                        and evidence.get("start_line") is not None
                        and evidence.get("verified") is not False
                    ):
                        got_spans.append(
                            (
                                evidence["path"],
                                evidence["start_line"],
                                evidence.get("end_line", evidence["start_line"]),
                            )
                        )
                    if (
                        evidence.get("source")
                        and evidence.get("relation")
                        and evidence.get("target")
                    ):
                        got_relations.add(
                            (
                                evidence["source"],
                                evidence["relation"],
                                evidence["target"],
                            )
                        )
            current_span_hits = len(set(got_spans) & gold_spans)
            current_relation_hits = len(got_relations & gold_relations)
            span_expected += len(gold_spans)
            span_retrieved += len(got_spans)
            span_hits += current_span_hits
            relation_expected += len(gold_relations)
            relation_retrieved += len(got_relations)
            relation_hits += current_relation_hits
            counts["span_hits"] += current_span_hits
            counts["span_retrieved"] += len(got_spans)
            counts["span_expected"] += len(gold_spans)
            counts["relation_hits"] += current_relation_hits
            counts["relation_retrieved"] += len(got_relations)
            counts["relation_expected"] += len(gold_relations)
            if track in {"lexical", "ast"} and gold_spans:
                rank = next(
                    (n for n, span in enumerate(got_spans, 1) if span in gold_spans),
                    None,
                )
                reciprocal_ranks.append(1 / rank if rank else 0.0)
                counts["reciprocal_ranks"].append(1 / rank if rank else 0.0)

        def scores(hit: int, retrieved: int, expected: int) -> dict[str, float]:
            precision = hit / retrieved if retrieved else 0.0
            recall = hit / expected if expected else 0.0
            return {
                "precision": precision,
                "recall": recall,
                "f1": 2 * precision * recall / (precision + recall)
                if precision + recall
                else 0.0,
            }

        per_track: dict[str, Any] = {}
        for track, counts in track_counts.items():
            track_metrics = {
                "source_spans": scores(
                    counts["span_hits"],
                    counts["span_retrieved"],
                    counts["span_expected"],
                ),
                "relations": scores(
                    counts["relation_hits"],
                    counts["relation_retrieved"],
                    counts["relation_expected"],
                ),
                "reciprocal_rank": sum(counts["reciprocal_ranks"])
                / len(counts["reciprocal_ranks"])
                if counts["reciprocal_ranks"]
                else 0.0,
            }
            if track == "multi-step":
                correct = counts["span_hits"] + counts["relation_hits"]
                expected = counts["span_expected"] + counts["relation_expected"]
                retrieved = counts["span_retrieved"] + counts["relation_retrieved"]
                track_metrics["evidence_completeness"] = (
                    correct / expected if expected else 0.0
                )
                track_metrics["source_grounded_correctness"] = (
                    correct / retrieved if retrieved else 0.0
                )
            per_track[track] = track_metrics
        # pyrefly: ignore[unsupported-operation]
        arm_record["metrics"] = {
            "status_counts": status_counts,
            "source_spans": scores(span_hits, span_retrieved, span_expected),
            "relations": scores(relation_hits, relation_retrieved, relation_expected),
            "reciprocal_rank": sum(reciprocal_ranks) / len(reciprocal_ranks)
            if reciprocal_ranks
            else 0.0,
            "per_track": per_track,
            "valid_queries": sum(
                # pyrefly: ignore[bad-index]
                1 for q in arm_record["queries"] if q["anchors_valid"]
            ),
            "invalid_queries": sum(
                # pyrefly: ignore[bad-index]
                1 for q in arm_record["queries"] if not q["anchors_valid"]
            ),
        }
    inventory_path = output / "source-inventory.txt"
    inventory_path.write_text(
        "".join(path + "\n" for path in inventory), encoding="utf-8"
    )
    report = {
        "schema_version": 1,
        "run_id": uuid.uuid4().hex,
        "repository": str(repo),
        "source_revision": revision,
        "expected_source_revision": expected_revision,
        "source_revision_matches": revision_match,
        "source_inventory_count": len(inventory),
        "source_inventory_sha256": hashlib.sha256(
            "\n".join(inventory).encode()
        ).hexdigest(),
        "source_inventory_file": str(inventory_path),
        "query_sha256": query_digest,
        "tool_versions": tool_versions,
        "index_freshness": {
            "zoekt": "current"
            if any(
                result.get("freshness") == "current"  # pyrefly: ignore[missing-attribute]
                for arm in arms
                for item in arm["queries"]
                for result in item["results"]  # pyrefly: ignore[bad-index, not-iterable]
                if result["tool"] == "zoekt"  # pyrefly: ignore[bad-index]
            )
            else "unavailable"
        },
        "index_size_bytes": sum(
            p.stat().st_size for p in (output / "indexes").rglob("*") if p.is_file()
        )
        if (output / "indexes").exists()
        else 0,
        "tool_cache": {"hits": cache_hits, "unique_executions": tool_executions},
        "ast_grep_cpu_limit_percent": ast_cpu_percent,
        "ast_grep_cpu_limit_enforcement": "Windows Job Object hard cap"
        if os.name == "nt" and not adapters_injected
        else "not enforced by injected adapter"
        if adapters_injected
        else "unavailable on this platform",
        "arms": arms,
    }
    (output / "report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return report
