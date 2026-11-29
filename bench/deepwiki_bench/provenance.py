"""Code and input provenance models and deterministic capture helpers."""

from __future__ import annotations

import hashlib
import json
import platform
import subprocess
from pathlib import Path
from typing import Protocol

from .models import BenchModel


class CodeProvenance(BenchModel):
    package_version: str
    python_version: str
    bench_revision: str | None = None
    bench_dirty: bool | None = None
    bench_worktree_digest: str | None = None
    dependency_digest: str | None = None
    code_digest: str


class InputProvenance(BenchModel):
    repo_path: str
    repo_revision: str | None = None
    repo_dirty: bool | None = None
    repo_worktree_digest: str | None = None
    repo_lock_digest: str | None = None
    questions_digest: str | None = None
    input_digest: str


class _ProvenanceContext(Protocol):
    repo: Path
    questions: Path | None
    out_dir: Path


def _git_worktree_snapshot(
    directory: Path, *, exclude_dir: Path | None = None
) -> tuple[str | None, bool | None, str | None]:
    root = Path(directory).resolve()
    pathspec: list[str] = ["--", "."]
    if exclude_dir is not None:
        try:
            relative = Path(exclude_dir).resolve().relative_to(root).as_posix()
        except ValueError:
            relative = ""
        if relative and relative != ".":
            pathspec.extend([f":(exclude){relative}", f":(exclude){relative}/**"])
    try:
        revision = subprocess.run(
            ["git", "-C", str(root), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            check=False,
            timeout=5,
        )
        head = revision.stdout.strip() or None
        if head is None:
            return None, None, None
        status = subprocess.run(
            ["git", "-C", str(root), "status", "--porcelain", *pathspec],
            capture_output=True,
            text=True,
            check=False,
            timeout=5,
        )
        if status.returncode != 0:
            return head, None, None
        dirty = bool(status.stdout.strip())
        if not dirty:
            return head, False, "clean"
        diff = subprocess.run(
            ["git", "-C", str(root), "diff", "--binary", "HEAD", *pathspec],
            capture_output=True,
            check=False,
            timeout=10,
        )
        if diff.returncode != 0:
            return head, True, None
        untracked = subprocess.run(
            [
                "git",
                "-C",
                str(root),
                "ls-files",
                "--others",
                "--exclude-standard",
                *pathspec,
            ],
            capture_output=True,
            text=True,
            check=False,
            timeout=5,
        )
        if untracked.returncode != 0:
            return head, True, None
        hasher = hashlib.sha256()
        hasher.update(diff.stdout)
        for line in sorted(
            entry.strip() for entry in untracked.stdout.splitlines() if entry.strip()
        ):
            path = root / line
            if path.is_file():
                hasher.update(line.encode("utf-8"))
                hasher.update(hashlib.sha256(path.read_bytes()).digest())
        return head, True, hasher.hexdigest()
    except (OSError, subprocess.SubprocessError):
        return None, None, None


def capture_code_provenance() -> CodeProvenance:
    package_version = _package_version()
    python_version = platform.python_version()
    bench_root = Path(__file__).resolve().parents[1]
    head, dirty, worktree = _git_worktree_snapshot(bench_root)

    dependency_hasher = hashlib.sha256()
    dependency_found = False
    for path in (bench_root / "uv.lock", bench_root / "pyproject.toml"):
        if path.is_file():
            dependency_hasher.update(path.name.encode("utf-8"))
            dependency_hasher.update(path.read_bytes())
            dependency_found = True
    dependency_digest = dependency_hasher.hexdigest() if dependency_found else None

    payload = {
        "package_version": package_version,
        "python_version": python_version,
        "bench_revision": head,
        "bench_dirty": dirty,
        "bench_worktree_digest": worktree,
        "dependency_digest": dependency_digest,
    }
    code_digest = hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    return CodeProvenance(
        package_version=package_version,
        python_version=python_version,
        bench_revision=head,
        bench_dirty=dirty,
        bench_worktree_digest=worktree,
        dependency_digest=dependency_digest,
        code_digest=code_digest,
    )


def capture_input_provenance(ctx: _ProvenanceContext) -> InputProvenance:
    repo_root = Path(ctx.repo).resolve()
    head, dirty, worktree = _git_worktree_snapshot(
        repo_root, exclude_dir=Path(ctx.out_dir)
    )
    lock_path = repo_root / "uv.lock"
    lock_digest = (
        hashlib.sha256(lock_path.read_bytes()).hexdigest()
        if lock_path.is_file()
        else None
    )
    questions_digest = None
    if ctx.questions is not None and Path(ctx.questions).is_file():
        questions_digest = hashlib.sha256(
            Path(ctx.questions).read_bytes()
        ).hexdigest()
    payload = {
        "repo_revision": head,
        "repo_dirty": dirty,
        "repo_worktree_digest": worktree,
        "repo_lock_digest": lock_digest,
        "questions_digest": questions_digest,
    }
    input_digest = hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    return InputProvenance(
        repo_path=str(repo_root),
        repo_revision=head,
        repo_dirty=dirty,
        repo_worktree_digest=worktree,
        repo_lock_digest=lock_digest,
        questions_digest=questions_digest,
        input_digest=input_digest,
    )


def _package_version() -> str:
    from importlib.metadata import PackageNotFoundError, version

    try:
        return version("deepwiki-bench")
    except PackageNotFoundError:
        return "0.1.0"
