"""Read-only inspection of persisted retrieval runs.

This module is the data layer behind ``deepwiki-bench inspect``. It loads the
artifacts written by :mod:`deepwiki_bench.runners.retrieval` and answers
questions about queries, ranked chunks, and their exact source spans. It never
writes to disk, talks to a provider, or caches anything: every call re-reads the
run directory so a run is always observed exactly as persisted.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from . import runio
from .metrics import first_line_hit as _first_line_hit
from .metrics import strict_hit as _strict_hit
from .models import Chunk, Query, RankedResult

__all__ = [
    "ChunkInspection",
    "QueryHit",
    "QueryInspection",
    "RunBundle",
    "inspect_chunk",
    "inspect_query",
    "load_run_bundle",
    "source_excerpt",
]

MANIFEST_NAME = "manifest.json"
QUERIES_NAME = "queries.jsonl"
RANKED_NAME = "ranked.jsonl"
CHUNKS_NAME = "chunks.jsonl"

_INDEX_REF = re.compile(r"^chunk-(\d+)$", re.IGNORECASE)
_NUMERIC_REF = re.compile(r"^(\d+)$")
_SPAN_REF = re.compile(r"^(?P<path>.+):(?P<start>\d+)-(?P<end>\d+)$", re.DOTALL)


@dataclass(frozen=True)
class RunBundle:
    """Every artifact needed to inspect one retrieval run."""

    run_dir: Path
    manifest: Mapping[str, Any]
    queries: tuple[Query, ...]
    ranked_by_query: Mapping[str, tuple[RankedResult, ...]]
    chunks: tuple[Chunk, ...]


@dataclass(frozen=True)
class QueryHit:
    """One ranked chunk for a query, with both retrieval hit definitions."""

    rank: int
    score: float
    chunk: Chunk
    strict_hit: bool
    first_line_hit: bool


@dataclass(frozen=True)
class QueryInspection:
    """A query, its target span, and its first ``top`` ranked hits."""

    query: Query
    hits: tuple[QueryHit, ...]
    total_hits: int


@dataclass(frozen=True)
class ChunkInspection:
    """A persisted chunk plus the exact source lines it covers."""

    chunk: Chunk
    chunk_index: int
    source_excerpt: str
    source_path: Path
    start_line: int
    end_line: int


def load_run_bundle(run_dir: Path) -> RunBundle:
    """Load ``manifest.json`` and the three JSONL artifacts from ``run_dir``.

    ``ranked.jsonl`` is grouped by query and ordered by ascending rank. Every
    query has an entry, even when it has no ranked results. A missing or
    malformed artifact raises :class:`ValueError` naming the file and, for JSONL
    records, the 1-based line number.
    """

    directory = _run_directory(run_dir)
    manifest = _read_manifest(directory)
    queries_path = runio.resolve_run_artifact(directory, QUERIES_NAME)
    chunks_path = runio.resolve_run_artifact(directory, CHUNKS_NAME)
    ranked_path = runio.resolve_run_artifact(directory, RANKED_NAME)

    queries: list[Query] = []
    query_lines: dict[str, int] = {}
    for number, payload in _read_jsonl(queries_path):
        try:
            query = Query.model_validate(payload)
        except ValidationError as exc:
            raise ValueError(
                f"{QUERIES_NAME} line {number}: invalid query record: {exc}"
            ) from exc
        if query.id in query_lines:
            raise ValueError(
                f"{QUERIES_NAME} line {number}: duplicate query id {query.id!r} "
                f"(first seen at line {query_lines[query.id]})"
            )
        query_lines[query.id] = number
        queries.append(query)

    chunks: list[Chunk] = []
    for number, payload in _read_jsonl(chunks_path):
        try:
            chunk = Chunk.model_validate(payload)
        except ValidationError as exc:
            raise ValueError(
                f"{CHUNKS_NAME} line {number}: invalid chunk record: {exc}"
            ) from exc
        chunks.append(chunk)

    grouped: dict[str, list[RankedResult]] = {query.id: [] for query in queries}
    ranked_lines: dict[tuple[str, int], int] = {}
    for number, payload in _read_jsonl(ranked_path):
        try:
            result = RankedResult.model_validate(payload)
        except ValidationError as exc:
            raise ValueError(
                f"{RANKED_NAME} line {number}: invalid ranked result: {exc}"
            ) from exc
        if result.query_id not in grouped:
            raise ValueError(
                f"{RANKED_NAME} line {number}: references unknown query id "
                f"{result.query_id!r}"
            )
        key = (result.query_id, result.rank)
        if key in ranked_lines:
            raise ValueError(
                f"{RANKED_NAME} line {number}: duplicate rank {result.rank} for "
                f"query {result.query_id!r} (first seen at line {ranked_lines[key]})"
            )
        ranked_lines[key] = number
        grouped[result.query_id].append(result)

    ranked_by_query = {
        query_id: tuple(sorted(results, key=lambda result: result.rank))
        for query_id, results in grouped.items()
    }
    return RunBundle(
        run_dir=directory,
        manifest=manifest,
        queries=tuple(queries),
        ranked_by_query=ranked_by_query,
        chunks=tuple(chunks),
    )


def inspect_query(run_dir: Path, query_id: str, *, top: int = 10) -> QueryInspection:
    """Return ``query_id``'s exact record, hit flags, and first ``top`` hits.

    ``total_hits`` counts every persisted ranked result for the query, not just
    those returned in ``hits``. Unknown query ids raise :class:`ValueError`.
    """

    if top < 1:
        raise ValueError(f"top must be at least 1: {top}")
    bundle = load_run_bundle(run_dir)
    query = next((candidate for candidate in bundle.queries if candidate.id == query_id), None)
    if query is None:
        raise ValueError(f"unknown query {query_id!r} in run {bundle.run_dir}")

    ranked = bundle.ranked_by_query.get(query_id, ())
    hits = tuple(
        QueryHit(
            rank=result.rank,
            score=result.score,
            chunk=result.chunk,
            strict_hit=_strict_hit(result.chunk, query),
            first_line_hit=_first_line_hit(result.chunk, query),
        )
        for result in ranked[:top]
    )
    return QueryInspection(query=query, hits=hits, total_hits=len(ranked))


def inspect_chunk(run_dir: Path, chunk_ref: str, *, repo: Path | None = None) -> ChunkInspection:
    """Return a chunk and its exact source excerpt.

    ``chunk_ref`` accepts ``"chunk-0001"`` (1-based position in
    ``chunks.jsonl``), a bare 1-based numeric index (``"1"``), or an exact
    ``"path:start-end"`` span such as ``"src/lib.rs:10-24"``. The repository is
    taken from ``repo`` when supplied, otherwise from the run manifest's
    ``repo.path`` (falling back to a parent manifest for child runs). Missing or
    ambiguous chunks and missing source files raise :class:`ValueError`.
    """

    bundle = load_run_bundle(run_dir)
    index, chunk = _resolve_chunk(bundle, chunk_ref)
    repository = Path(repo) if repo is not None else _repository(bundle)
    excerpt = source_excerpt(
        repository,
        chunk.file,
        chunk.start_line,
        chunk.end_line,
    )
    return ChunkInspection(
        chunk=chunk,
        chunk_index=index + 1,
        source_excerpt=excerpt,
        source_path=_resolve_source_file(repository, chunk.file),
        start_line=chunk.start_line,
        end_line=chunk.end_line,
    )


def source_excerpt(
    repo: Path,
    file: str,
    start: int,
    end: int,
    *,
    context: int = 0,
) -> str:
    """Return the exact 1-based inclusive ``start``..``end`` lines of ``file``.

    ``file`` may be repository-relative or absolute. ``context`` extends the
    excerpt by that many surrounding lines, clamped to the file bounds. Lines
    are joined with ``"\\n"`` and line terminators are not included. Out-of-range
    spans and non-negative-context violations raise :class:`ValueError`.
    """

    if context < 0:
        raise ValueError(f"context must be non-negative: {context}")

    repository = Path(repo).expanduser()
    if not repository.is_dir():
        raise ValueError(f"repository directory does not exist: {repository}")
    path = _resolve_source_file(repository, file)

    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        raise ValueError(f"cannot read source file {path}: {exc}") from exc
    lines = text.splitlines()

    if start < 1:
        raise ValueError(f"start line must be at least 1: {start}")
    if end < start:
        raise ValueError(f"end line {end} must not precede start line {start}")
    if start > len(lines):
        raise ValueError(
            f"start line {start} is out of range for {path}: file has {len(lines)} lines"
        )
    if end > len(lines):
        raise ValueError(
            f"end line {end} is out of range for {path}: file has {len(lines)} lines"
        )

    low = max(1, start - context)
    high = min(len(lines), end + context)
    return "\n".join(lines[low - 1 : high])


def _run_directory(run_dir: Path) -> Path:
    directory = Path(run_dir)
    if not directory.exists():
        raise ValueError(f"run directory does not exist: {directory}")
    if not directory.is_dir():
        raise ValueError(f"run path is not a directory: {directory}")
    return directory


def _read_manifest(run_dir: Path) -> dict[str, Any]:
    path = run_dir / MANIFEST_NAME
    if not path.is_file():
        raise ValueError(f"missing required artifact: {path}")
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise ValueError(f"missing required artifact: {path}") from exc
    except (OSError, UnicodeDecodeError) as exc:
        raise ValueError(f"cannot read {MANIFEST_NAME} at {path}: {exc}") from exc
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"malformed {MANIFEST_NAME} at {path}: {exc}") from exc
    if not isinstance(payload, dict):
        raise ValueError(f"malformed {MANIFEST_NAME} at {path}: expected a JSON object")
    return payload


def _read_jsonl(path: Path) -> list[tuple[int, dict[str, Any]]]:
    if not path.is_file():
        raise ValueError(f"missing required artifact: {path}")
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise ValueError(f"cannot read {path.name} at {path}: {exc}") from exc

    records: list[tuple[int, dict[str, Any]]] = []
    for number, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            payload = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(
                f"{path.name} line {number}: invalid JSON: {exc.msg}"
            ) from exc
        if not isinstance(payload, dict):
            raise ValueError(f"{path.name} line {number}: expected a JSON object")
        records.append((number, payload))
    return records


def _resolve_chunk(bundle: RunBundle, chunk_ref: str) -> tuple[int, Chunk]:
    reference = chunk_ref.strip()

    match = _INDEX_REF.match(reference)
    if match is not None:
        return _chunk_at(bundle, int(match.group(1)), chunk_ref)
    if _NUMERIC_REF.match(reference):
        return _chunk_at(bundle, int(reference), chunk_ref)

    span = _SPAN_REF.match(reference)
    if span is not None:
        return _chunk_by_span(
            bundle,
            span.group("path"),
            int(span.group("start")),
            int(span.group("end")),
            chunk_ref,
        )

    raise ValueError(
        f"invalid chunk reference {chunk_ref!r}; expected 'chunk-0001', "
        "a 1-based chunk index, or 'path:start-end'"
    )


def _chunk_at(bundle: RunBundle, index: int, chunk_ref: str) -> tuple[int, Chunk]:
    if index < 1 or index > len(bundle.chunks):
        raise ValueError(
            f"chunk index {index} from reference {chunk_ref!r} is out of range: "
            f"run {bundle.run_dir} has {len(bundle.chunks)} chunks"
        )
    return index - 1, bundle.chunks[index - 1]


def _chunk_by_span(
    bundle: RunBundle,
    file: str,
    start: int,
    end: int,
    chunk_ref: str,
) -> tuple[int, Chunk]:
    if start < 1 or end < start:
        raise ValueError(
            f"invalid span in chunk reference {chunk_ref!r}: spans are 1-based "
            "and inclusive"
        )

    matches = [
        (index, chunk)
        for index, chunk in enumerate(bundle.chunks)
        if Path(chunk.file) == Path(file)
        and chunk.start_line == start
        and chunk.end_line == end
    ]
    if not matches:
        raise ValueError(f"no chunk matches {chunk_ref!r} in run {bundle.run_dir}")

    distinct: list[tuple[int, Chunk]] = []
    for index, chunk in matches:
        if not any(chunk == seen for _, seen in distinct):
            distinct.append((index, chunk))
    if len(distinct) > 1:
        raise ValueError(
            f"chunk reference {chunk_ref!r} is ambiguous: {len(distinct)} chunks "
            f"share that span in run {bundle.run_dir}"
        )
    return distinct[0]


def _repository(bundle: RunBundle) -> Path:
    path = _manifest_repository(bundle.manifest)
    if path is None:
        parent_id = bundle.manifest.get("parent_run_id")
        if isinstance(parent_id, str) and parent_id:
            parent = _parent_manifest(bundle.run_dir, parent_id)
            if parent is not None:
                path = _manifest_repository(parent)
    if path is None:
        raise ValueError(
            f"cannot resolve repository for run {bundle.run_dir}: "
            f"{MANIFEST_NAME} has no repo.path; pass repo=<path>"
        )
    return path.resolve()


def _manifest_repository(manifest: Mapping[str, Any]) -> Path | None:
    repo = manifest.get("repo")
    if not isinstance(repo, Mapping):
        return None
    raw = repo.get("path")
    if not isinstance(raw, str) or not raw:
        return None
    path = Path(raw).expanduser()
    if not path.is_absolute():
        path = Path.cwd() / path
    return path


def _parent_manifest(run_dir: Path, parent_id: str) -> dict[str, Any] | None:
    path = run_dir.parent / parent_id / MANIFEST_NAME
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"malformed parent {MANIFEST_NAME} at {path}: {exc}") from exc
    if not isinstance(payload, dict):
        raise ValueError(f"malformed parent {MANIFEST_NAME} at {path}: expected a JSON object")
    return payload


def _resolve_source_file(repo: Path, file: str) -> Path:
    repository = Path(repo).expanduser()
    target = Path(file).expanduser()
    if not target.is_absolute():
        target = repository / target
    try:
        target = target.resolve()
    except OSError as exc:
        raise ValueError(
            f"cannot resolve source file {file!r} in repository {repository}: {exc}"
        ) from exc
    if not target.exists():
        raise ValueError(f"source file not found: {target}")
    if not target.is_file():
        raise ValueError(f"source path is not a file: {target}")
    return target
