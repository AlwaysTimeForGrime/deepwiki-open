"""Rollback helpers for transactional publication of results and indexes."""

from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path


def _generated_index_paths(root: Path) -> set[Path]:
    return {root / "index.json", *root.rglob("AGENTS.md"), *root.rglob("INDEX.md")}


def snapshot_generated_indexes(root: Path) -> dict[Path, bytes]:
    """Capture generated catalog files so a failed publish can restore them exactly."""
    if not root.exists():
        return {}
    paths = _generated_index_paths(root)
    return {path: path.read_bytes() for path in paths if path.is_file()}


def restore_generated_indexes(root: Path, snapshots: dict[Path, bytes]) -> None:
    """Remove new catalog files and restore previous bytes with per-file atomic replaces."""
    if root.exists():
        current = _generated_index_paths(root)
        for path in current - snapshots.keys():
            if path.is_file():
                path.unlink()
    for path, content in snapshots.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(prefix=f".{path.name}.rollback-", dir=path.parent)
        tmp = Path(name)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(content)
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)


def reserve_sibling(path: Path, *, prefix: str, parent: Path | None = None) -> Path:
    reserved = Path(tempfile.mkdtemp(prefix=prefix, dir=parent or path.parent))
    reserved.rmdir()
    return reserved


def rollback_directory(
    destination: Path,
    backup: Path | None,
    *,
    installed: bool,
    label: str,
    parking_parent: Path | None = None,
) -> list[str]:
    """Restore a backup; retain both paths if restoration itself fails."""
    errors: list[str] = []
    parked: Path | None = None
    backup_restored = backup is None or not backup.exists()
    if installed and destination.exists():
        try:
            if backup is not None and backup.exists():
                parked = reserve_sibling(
                    destination,
                    prefix=f".{destination.name}.failed-",
                    parent=parking_parent,
                )
                os.replace(destination, parked)
            else:
                shutil.rmtree(destination)
        except Exception as exc:
            errors.append(f"Could not move/remove failed {label} {destination}: {exc}")
    if backup is not None and backup.exists() and not destination.exists():
        try:
            os.replace(backup, destination)
            backup_restored = True
        except Exception as exc:
            errors.append(f"Could not restore previous {label} from {backup} to {destination}: {exc}")
    if parked is not None and parked.exists():
        if backup_restored:
            try:
                shutil.rmtree(parked)
            except Exception as exc:
                errors.append(f"Could not remove failed {label} candidate at {parked}: {exc}")
        else:
            errors.append(f"Retained failed {label} candidate at {parked}; previous copy remains at {backup}")
    return errors
