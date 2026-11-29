"""Filesystem access and canonical run discovery for benchmark results."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path, PurePosixPath
from typing import Any

from . import runio
from .results_models import LevelMeta, MetaKind, ResultsError, RunRecord, validate_run_id


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        while chunk := stream.read(65536):
            h.update(chunk)
    return h.hexdigest()


def read_json(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as stream:
        return json.load(stream)


def load_meta(path: Path, *, kind: MetaKind, fallback_title: str) -> LevelMeta:
    meta_file = path / "meta.json"
    if meta_file.is_file():
        return LevelMeta.model_validate(read_json(meta_file))
    return LevelMeta(kind=kind, title=fallback_title)


def ensure_meta(path: Path, *, kind: MetaKind, title: str) -> LevelMeta:
    meta_file = path / "meta.json"
    if meta_file.is_file():
        return LevelMeta.model_validate(read_json(meta_file))
    meta = LevelMeta(kind=kind, title=title)
    path.mkdir(parents=True, exist_ok=True)
    runio.write_json(meta_file, meta.model_dump(mode="json", exclude_none=True))
    return meta


def discover_runs(root: Path) -> tuple[RunRecord, ...]:
    """Discover, validate, and sort all runs under root."""
    if not root.is_dir():
        return ()

    records: list[RunRecord] = []
    seen_ids: set[str] = set()
    for record_path in root.rglob("run.json"):
        run_dir = record_path.parent
        run_id = run_dir.name
        validate_run_id(run_id)
        record = RunRecord.model_validate(read_json(record_path))

        if record.run_id != run_id:
            raise ResultsError(
                f"Directory {run_dir} does not match record run_id {record.run_id}"
            )

        expected_rel = (
            PurePosixPath(record.repo.name)
            / record.campaign
            / record.experiment
            / record.variant
            / "runs"
            / record.run_id
        )
        actual_rel = PurePosixPath(run_dir.relative_to(root)).as_posix()
        if actual_rel != expected_rel.as_posix():
            raise ResultsError(
                f"Path mismatch for run {record.run_id}: expected {expected_rel}, got {actual_rel}"
            )

        composite_key = (
            f"{record.repo.name}/{record.campaign}/{record.experiment}/"
            f"{record.variant}/{record.run_id}"
        )
        if composite_key in seen_ids:
            raise ResultsError(f"Duplicate run ID detected: {composite_key}")
        seen_ids.add(composite_key)
        records.append(record)

    records.sort(
        key=lambda record: (
            record.repo.name,
            record.campaign,
            record.experiment,
            record.variant,
            record.created_at,
        )
    )
    return tuple(records)


def write_if_changed(path: Path, content: str, *, check: bool) -> bool:
    normalized = content.replace("\r\n", "\n")
    if path.is_file():
        existing = path.read_text(encoding="utf-8").replace("\r\n", "\n")
        if existing == normalized:
            return False
    if check:
        return True
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = path.with_suffix(".tmp")
    temp_path.write_text(normalized, encoding="utf-8")
    temp_path.replace(path)
    return True
