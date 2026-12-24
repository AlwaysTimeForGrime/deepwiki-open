"""Tests for scripts/codemap_ctx.py."""

from __future__ import annotations

from collections.abc import Sequence
import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "codemap_ctx.py"
_SPEC = importlib.util.spec_from_file_location("codemap_ctx", _SCRIPT)
assert _SPEC is not None and _SPEC.loader is not None
codemap_ctx = importlib.util.module_from_spec(_SPEC)
sys.modules["codemap_ctx"] = codemap_ctx
_SPEC.loader.exec_module(codemap_ctx)


def _proc(
    args: Sequence[str], stdout: str = "", stderr: str = "", returncode: int = 0
) -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(
        args=args, returncode=returncode, stdout=stdout, stderr=stderr
    )


def _which_codemap(name: str) -> str:
    return name


def test_prep_creates_uuid_context_with_raw_json_deps_and_timestamped_task(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    target = tmp_path / "proj"
    target.mkdir()
    (target / "pyproject.toml").write_text("[project]\nname='proj'\n", encoding="utf-8")
    deps_obj = {
        "schema_version": "codemap.analysis/v1",
        "root": str(target),
        "mode": "deps",
        "files": [
            {
                "path": "a.py",
                "language": "python",
                "functions": ["foo"],
                "imports": ["os"],
            }
        ],
    }

    calls: list[list[str]] = []

    def fake_run(cmd: Sequence[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        if cmd[0] == "git":
            if cmd[1] == "rev-parse" and "--show-toplevel" in cmd:
                return _proc(cmd, stdout=f"{target}\n")
            if cmd[1] == "rev-parse":
                return _proc(cmd, stdout="abc1234\n")
            if cmd[1] == "status":
                return _proc(cmd, stdout=" M existing.py\n")
            raise AssertionError(f"unexpected git call: {cmd}")
        calls.append(list(cmd))
        if "--deps" in cmd:
            return _proc(cmd, stdout=json.dumps(deps_obj))
        if "--file" in cmd:
            return _proc(cmd, stdout="IMPORTS: os\nIMPORTED BY: none\n")
        if "find" in cmd:
            return _proc(cmd, stdout="proj/a.py\n  matched: foo\n")
        raise AssertionError(f"unexpected codemap call: {cmd}")

    monkeypatch.setattr(codemap_ctx.shutil, "which", _which_codemap)
    monkeypatch.setattr(codemap_ctx.subprocess, "run", fake_run)

    rc = codemap_ctx.main(
        [
            "prep",
            str(target),
            "--task-text",
            "Fix bug in a.py",
            "--task-solution",
            "Validate input first",
            "--file",
            "a.py",
            "--query",
            "foo",
        ]
    )
    assert rc == 0
    ctx_dir = Path(capsys.readouterr().out.strip())
    assert ctx_dir.parent == target
    assert ctx_dir.name.startswith("_AGENTCTX_")

    deps_file = ctx_dir / "_DEPS.json"
    meta_file = ctx_dir / "_META.json"
    task_file = ctx_dir / "_TASK.md"
    assert deps_file.is_file()
    assert meta_file.is_file()
    assert task_file.is_file()

    # _DEPS.json must contain the raw deps JSON object and no timestamp.
    loaded_deps = json.loads(deps_file.read_text(encoding="utf-8"))
    assert loaded_deps == deps_obj
    assert "Created" not in loaded_deps

    loaded_meta = json.loads(meta_file.read_text(encoding="utf-8"))
    assert loaded_meta["start_head"] == "abc1234"
    assert loaded_meta["git_root"] == str(target.resolve())
    assert loaded_meta["dirty_at_prep"] == [" M existing.py"]

    task_text = task_file.read_text(encoding="utf-8")
    assert "**Created**:" in task_text
    assert "`abc1234`" in task_text
    assert "` M existing.py`" in task_text
    assert "Fix bug in a.py" in task_text
    assert "Validate input first" in task_text
    assert "IMPORTS: os" in task_text
    assert "matched: foo" in task_text
    assert len(calls) == 3


def test_prep_requires_pyproject_toml_in_directory(tmp_path: Path) -> None:
    sub = tmp_path / "cerberus_bench" / "reflex"
    sub.mkdir(parents=True)
    with pytest.raises(SystemExit, match="pyproject.toml"):
        codemap_ctx.main(
            [
                "prep",
                str(sub),
                "--task-text",
                "Scoped task",
                "--task-solution",
                "Plan",
            ]
        )


def test_prep_requires_task_text_and_task_solution(tmp_path: Path) -> None:
    with pytest.raises(SystemExit):
        codemap_ctx.main(["prep", str(tmp_path), "--task-text", "only text"])
    with pytest.raises(SystemExit):
        codemap_ctx.main(["prep", str(tmp_path), "--task-solution", "only plan"])


def test_finalize_writes_structural_diff_and_blast_radius(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    target = tmp_path / "proj"
    ctx = target / "_AGENTCTX_123456789abc"
    ctx.mkdir(parents=True)
    before = {
        "schema_version": "codemap.analysis/v1",
        "root": str(target),
        "mode": "deps",
        "files": [
            {"path": "a.py", "functions": ["foo"], "imports": ["os"]},
        ],
    }
    after: dict[str, Any] = {
        "schema_version": "codemap.analysis/v1",
        "root": str(target),
        "mode": "deps",
        "files": [
            {"path": "a.py", "functions": ["foo", "bar"], "imports": ["os", "sys"]},
            {"path": "b.py", "functions": ["baz"], "imports": []},
        ],
    }
    (ctx / "_DEPS.json").write_text(json.dumps(before), encoding="utf-8")
    (ctx / "_META.json").write_text(
        json.dumps(
            {
                "created_at": "2026-12-23T20:30:00-05:00",
                "root": str(target),
                "start_head": "deadbeef",
                "dirty_at_prep": [" M pre_existing.py"],
            }
        ),
        encoding="utf-8",
    )

    blast_refs: list[str] = []

    def fake_run(cmd: Sequence[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        if cmd[0] == "git" and cmd[1] == "rev-parse" and "--show-toplevel" in cmd:
            return _proc(cmd, stdout=f"{target}\n")
        if "--deps" in cmd:
            return _proc(cmd, stdout=json.dumps(after))
        if "blast-radius" in cmd:
            blast_refs.append(cmd[cmd.index("--ref") + 1])
            return _proc(cmd, stdout="# Codemap Blast Radius\nChanged: a.py, b.py\n")
        if "handoff" in cmd:
            return _proc(cmd, stdout="HANDOFF SUMMARY\n")
        raise AssertionError(f"unexpected call: {cmd}")

    monkeypatch.setattr(codemap_ctx.shutil, "which", _which_codemap)
    monkeypatch.setattr(codemap_ctx.subprocess, "run", fake_run)

    # Default --ref resolves to start_head captured in _META.json.
    rc = codemap_ctx.main(["finalize", str(ctx), "--handoff"])
    assert rc == 0
    out_path = Path(capsys.readouterr().out.strip())
    assert out_path == ctx / "_FINALIZE.md"
    assert blast_refs == ["deadbeef"]

    text = out_path.read_text(encoding="utf-8")
    assert "**Finalized**:" in text
    assert "working tree at finalize vs. `_DEPS.json` at prep" in text
    assert "working tree at finalize vs. git ref `deadbeef`" in text
    assert "` M pre_existing.py`" in text
    assert "`b.py`" in text
    assert "+imports(sys)" in text
    assert "+fns(bar)" in text
    assert "Changed: a.py, b.py" in text
    assert "HANDOFF SUMMARY" in text


def test_finalize_uses_git_toplevel_for_blast_radius_and_handoff(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    repo_root = (tmp_path / "repo").resolve()
    target = repo_root / "bench"
    ctx = target / "_AGENTCTX_abcdef012345"
    ctx.mkdir(parents=True)
    baseline: dict[str, Any] = {
        "schema_version": "codemap.analysis/v1",
        "root": str(target),
        "mode": "deps",
        "files": [],
    }
    (ctx / "_DEPS.json").write_text(json.dumps(baseline), encoding="utf-8")
    (ctx / "_META.json").write_text(
        json.dumps(
            {
                "created_at": "2026-12-23T20:30:00-05:00",
                "root": str(target),
                "git_root": str(repo_root),
                "start_head": "cafebabe",
                "dirty_at_prep": [],
            }
        ),
        encoding="utf-8",
    )

    recorded: list[tuple[list[str], Path | None]] = []

    def fake_run(cmd: Sequence[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        recorded.append((list(cmd), kwargs.get("cwd")))
        if "--deps" in cmd:
            return _proc(cmd, stdout=json.dumps(baseline))
        if "blast-radius" in cmd:
            return _proc(cmd, stdout="# Codemap Blast Radius\nChanged: 6 shown of 6\n")
        if "handoff" in cmd:
            return _proc(cmd, stdout="## Handoff\n")
        raise AssertionError(f"unexpected call: {cmd}")

    monkeypatch.setattr(codemap_ctx.shutil, "which", _which_codemap)
    monkeypatch.setattr(codemap_ctx.subprocess, "run", fake_run)

    rc = codemap_ctx.main(["finalize", str(ctx), "--handoff"])
    assert rc == 0
    out_path = Path(capsys.readouterr().out.strip())
    assert recorded == [
        (["codemap", "--deps", "--json", str(target)], target),
        (["codemap", "blast-radius", "-md", "--ref", "cafebabe", str(repo_root)], repo_root),
        (["codemap", "handoff", "-no-save", "--ref", "cafebabe"], repo_root),
    ]
    text = out_path.read_text(encoding="utf-8")
    assert "**Blast Radius Scope**:" in text
    assert repo_root.as_posix() in text


def test_passthrough_subcommands_forward_arguments(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[list[str]] = []

    def fake_run(cmd: Sequence[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        seen.append(list(cmd))
        return _proc(cmd, returncode=0)

    monkeypatch.setattr(codemap_ctx.shutil, "which", _which_codemap)
    monkeypatch.setattr(codemap_ctx.subprocess, "run", fake_run)

    assert codemap_ctx.main(["find", "--json", "validate_trace"]) == 0
    assert codemap_ctx.main(["file", "--json", "a.py"]) == 0
    assert codemap_ctx.main(["deps", "--json", "."]) == 0
    assert codemap_ctx.main(["blast", "-md", "--ref", "HEAD", "."]) == 0
    assert codemap_ctx.main(["handoff", "-no-save", "--help"]) == 0

    assert seen == [
        ["codemap", "find", "--json", "validate_trace"],
        ["codemap", "--json", "--file", "a.py"],
        ["codemap", "--deps", "--json", "."],
        ["codemap", "blast-radius", "-md", "--ref", "HEAD", "."],
        ["codemap", "handoff", "-no-save", "--help"],
    ]
