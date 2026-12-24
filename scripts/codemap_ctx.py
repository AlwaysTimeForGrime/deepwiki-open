"""Codemap workflow wrapper for agent task context and pass-through queries.

Provides thin pass-throughs for the five core codemap subtools (``find``,
``file``, ``deps``, ``blast``, ``handoff``) plus ``prep`` and ``finalize``
commands that manage isolated ``_AGENTCTX_<uuid>/`` directories.

Examples:
    python scripts/codemap_ctx.py prep bench --task-text "..." --task-solution "..."
    python scripts/codemap_ctx.py finalize bench/_AGENTCTX_<uuid>
    python scripts/codemap_ctx.py find validate_trace_artifact
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import uuid
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_PASSTHROUGH_MAP: dict[str, tuple[str, ...]] = {
    "find": ("find",),
    "file": ("--file",),
    "deps": ("--deps",),
    "blast": ("blast-radius",),
    "handoff": ("handoff",),
}

_TASK_FILENAME = "_TASK.md"
_DEPS_FILENAME = "_DEPS.json"
_META_FILENAME = "_META.json"
_FINALIZE_FILENAME = "_FINALIZE.md"


def _codemap_binary() -> str:
    found = shutil.which("codemap")
    if found:
        return found
    raise SystemExit("codemap not found on PATH")


def _run_codemap(
    args: Sequence[str], *, cwd: Path | None = None, check: bool = True
) -> subprocess.CompletedProcess[str]:
    cmd = [_codemap_binary(), *args]
    result = subprocess.run(
        cmd,
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if check and result.returncode != 0:
        detail = result.stderr.strip() or result.stdout.strip() or f"exit {result.returncode}"
        raise SystemExit(f"codemap failed ({' '.join(args)}): {detail}")
    return result


def _strip_deps(payload: Mapping[str, Any]) -> dict[str, Any]:
    files = payload.get("files")
    slim_files = (
        [
            {
                "path": entry.get("path"),
                "imports": entry.get("imports", []),
            }
            for entry in files
            if isinstance(entry, Mapping)
        ]
        if isinstance(files, list)
        else []
    )
    return {
        "schema_version": payload.get("schema_version"),
        "root": payload.get("root"),
        "mode": payload.get("mode"),
        "files": slim_files,
    }


def _index_files(payload: Mapping[str, Any]) -> dict[str, dict[str, set[str]]]:
    indexed: dict[str, dict[str, set[str]]] = {}
    files = payload.get("files")
    if not isinstance(files, list):
        return indexed
    for entry in files:
        if not isinstance(entry, Mapping):
            continue
        path = entry.get("path")
        if not isinstance(path, str):
            continue
        imports = entry.get("imports")
        functions = entry.get("functions")
        indexed[path] = {
            "imports": {str(x) for x in imports} if isinstance(imports, list) else set(),
            "functions": {str(x) for x in functions} if isinstance(functions, list) else set(),
        }
    return indexed


def _format_diff(
    baseline: Mapping[str, Any], current: Mapping[str, Any]
) -> list[str]:
    before = _index_files(baseline)
    after = _index_files(current)
    added_files = sorted(set(after) - set(before))
    removed_files = sorted(set(before) - set(after))
    changed_imports: list[str] = []
    changed_functions: list[str] = []

    for path in sorted(set(before) & set(after)):
        imp_add = sorted(after[path]["imports"] - before[path]["imports"])
        imp_del = sorted(before[path]["imports"] - after[path]["imports"])
        if imp_add or imp_del:
            parts = []
            if imp_add:
                parts.append(f"+imports({', '.join(imp_add)})")
            if imp_del:
                parts.append(f"-imports({', '.join(imp_del)})")
            changed_imports.append(f"- `{path}`: " + "; ".join(parts))

        fn_add = sorted(after[path]["functions"] - before[path]["functions"])
        fn_del = sorted(before[path]["functions"] - after[path]["functions"])
        if fn_add or fn_del:
            parts = []
            if fn_add:
                parts.append(f"+fns({', '.join(fn_add)})")
            if fn_del:
                parts.append(f"-fns({', '.join(fn_del)})")
            changed_functions.append(f"- `{path}`: " + "; ".join(parts))

    lines: list[str] = []
    if added_files:
        lines.append("### Added Files")
        lines.extend(f"- `{p}`" for p in added_files)
    if removed_files:
        lines.append("### Removed Files")
        lines.extend(f"- `{p}`" for p in removed_files)
    if changed_imports:
        lines.append("### Changed Imports")
        lines.extend(changed_imports)
    if changed_functions:
        lines.append("### Changed Functions")
        lines.extend(changed_functions)
    if not lines:
        lines.append("No structural file, import, or function changes detected.")
    return lines


def _timestamp_line() -> str:
    local_now = datetime.now().astimezone()
    utc_now = local_now.astimezone(timezone.utc)
    return (
        f"{local_now.isoformat(timespec='seconds')} "
        f"({utc_now.strftime('%Y-%m-%dT%H:%M:%SZ')})"
    )


def _run_git(
    args: Sequence[str], *, cwd: Path
) -> subprocess.CompletedProcess[str] | None:
    if shutil.which("git") is None:
        return None
    return subprocess.run(
        ["git", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


def _git_toplevel(target_dir: Path) -> Path | None:
    proc = _run_git(["rev-parse", "--show-toplevel"], cwd=target_dir)
    if proc is None or proc.returncode != 0:
        return None
    raw = proc.stdout.strip()
    return Path(raw).resolve() if raw else None


def _git_state(target_dir: Path) -> tuple[str | None, list[str]]:
    head_proc = _run_git(["rev-parse", "HEAD"], cwd=target_dir)
    if head_proc is None or head_proc.returncode != 0:
        return None, []
    start_head = head_proc.stdout.strip() or None
    status_proc = _run_git(["status", "--porcelain", "--", "."], cwd=target_dir)
    dirty = (
        [line.rstrip() for line in status_proc.stdout.splitlines() if line.strip()]
        if status_proc is not None and status_proc.returncode == 0
        else []
    )
    return start_head, dirty


def _cmd_prep(args: argparse.Namespace) -> int:
    target_dir = args.directory.resolve()
    if not target_dir.is_dir():
        raise SystemExit(f"target directory does not exist: {target_dir}")
    if not (target_dir / "pyproject.toml").is_file():
        raise SystemExit(
            f"directory must be a project root containing pyproject.toml: {target_dir}"
        )

    deps_proc = _run_codemap(["--deps", "--json", str(target_dir)], cwd=target_dir)
    try:
        deps_payload = json.loads(deps_proc.stdout)
    except json.JSONDecodeError as exc:
        raise SystemExit(f"codemap --deps --json returned invalid JSON: {exc}") from exc
    if not isinstance(deps_payload, dict):
        raise SystemExit("codemap --deps --json must return a JSON object")

    if args.slim:
        deps_payload = _strip_deps(deps_payload)

    created_at = _timestamp_line()
    start_head, dirty_at_prep = _git_state(target_dir)
    git_root = _git_toplevel(target_dir)

    ctx_dir = target_dir / f"_AGENTCTX_{uuid.uuid4().hex[:12]}"
    ctx_dir.mkdir(parents=True, exist_ok=False)

    deps_path = ctx_dir / _DEPS_FILENAME
    deps_path.write_text(json.dumps(deps_payload, indent=2) + "\n", encoding="utf-8")

    meta_path = ctx_dir / _META_FILENAME
    meta_path.write_text(
        json.dumps(
            {
                "created_at": created_at,
                "root": str(target_dir),
                "git_root": str(git_root) if git_root is not None else None,
                "start_head": start_head,
                "dirty_at_prep": dirty_at_prep,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )

    dirty_block = (
        [f"  - `{entry}`" for entry in dirty_at_prep]
        if dirty_at_prep
        else ["  - (clean working tree)"]
    )

    task_lines = [
        "# Agent Task Context",
        "",
        f"- **Created**: {created_at}",
        f"- **Directory**: `{target_dir.as_posix()}`",
        f"- **Context Dir**: `{ctx_dir.as_posix()}`",
        f"- **Starting HEAD**: `{start_head or '(not a git repository)'}`",
        "- **Dirty Paths at Prep**:",
        *dirty_block,
        f"- **Deps Baseline**: `{deps_path.name}` (query via `jq`, do not load raw into context)",
        "",
        "## Task",
        "",
        args.task_text.strip(),
        "",
        "## Proposed Solution",
        "",
        args.task_solution.strip(),
    ]

    if args.file:
        task_lines.extend(["", "## Target File Context (`codemap --file`)"])
        for file_arg in args.file:
            proc = _run_codemap(["--file", file_arg], cwd=target_dir, check=False)
            body = (proc.stdout or proc.stderr).strip() or "(no output)"
            task_lines.extend(["", f"### `{file_arg}`", "", "```text", body, "```"])

    if args.query:
        task_lines.extend(["", "## Symbol Search (`codemap find`)"])
        for query in args.query:
            proc = _run_codemap(["find", query], cwd=target_dir, check=False)
            body = (proc.stdout or proc.stderr).strip() or "(no output)"
            task_lines.extend(["", f"### `{query}`", "", "```text", body, "```"])

    task_path = ctx_dir / _TASK_FILENAME
    task_path.write_text("\n".join(task_lines) + "\n", encoding="utf-8")

    print(ctx_dir)
    return 0


def _cmd_finalize(args: argparse.Namespace) -> int:
    ctx_dir = args.ctx_dir.resolve()
    if not ctx_dir.is_dir():
        raise SystemExit(f"context directory does not exist: {ctx_dir}")
    deps_path = ctx_dir / _DEPS_FILENAME
    if not deps_path.is_file():
        raise SystemExit(f"missing baseline deps file: {deps_path}")

    baseline = json.loads(deps_path.read_text(encoding="utf-8"))
    meta_path = ctx_dir / _META_FILENAME
    meta: Mapping[str, Any] = (
        json.loads(meta_path.read_text(encoding="utf-8"))
        if meta_path.is_file()
        else {}
    )
    root_raw = baseline.get("root") if isinstance(baseline, Mapping) else None
    target_dir = Path(root_raw).resolve() if isinstance(root_raw, str) else ctx_dir.parent

    start_head = meta.get("start_head") if isinstance(meta.get("start_head"), str) else None
    prep_created = meta.get("created_at") if isinstance(meta.get("created_at"), str) else None
    dirty_raw = meta.get("dirty_at_prep")
    dirty_at_prep = (
        [str(item) for item in dirty_raw] if isinstance(dirty_raw, list) else []
    )
    base_ref = args.ref if args.ref is not None else (start_head or "HEAD")
    git_root_raw = meta.get("git_root")
    git_root = (
        Path(git_root_raw).resolve()
        if isinstance(git_root_raw, str) and git_root_raw
        else _git_toplevel(target_dir)
    )
    # codemap matches `git diff` paths (repo-root relative) against its scan
    # graph, so running blast-radius/handoff against a subdirectory misses
    # tracked edits unless scoped to the git repository root.
    blast_root = git_root or target_dir

    current_proc = _run_codemap(["--deps", "--json", str(target_dir)], cwd=target_dir)
    current = json.loads(current_proc.stdout)

    diff_lines = _format_diff(baseline, current)

    blast_proc = _run_codemap(
        ["blast-radius", "-md", "--ref", base_ref, str(blast_root)],
        cwd=blast_root,
        check=False,
    )
    blast_body = (blast_proc.stdout or blast_proc.stderr).strip() or "(no blast-radius output)"

    dirty_note = (
        [f"  - `{entry}`" for entry in dirty_at_prep]
        if dirty_at_prep
        else ["  - (clean working tree at prep)"]
    )

    scope_lines = (
        [
            f"- **Blast Radius Scope**: `{blast_root.as_posix()}` "
            "(git repo root; required so `codemap` matches repo-relative `git diff` paths)"
        ]
        if blast_root != target_dir
        else []
    )

    out_lines = [
        "# Agent Task Finalization",
        "",
        f"- **Finalized**: {_timestamp_line()}",
        f"- **Prep Created**: {prep_created or '(unknown)'}",
        f"- **Directory**: `{target_dir.as_posix()}`",
        *scope_lines,
        f"- **Starting HEAD at Prep**: `{start_head or '(unknown)'}`",
        f"- **Git Base Ref Used**: `{base_ref}`",
        "- **Pre-existing Dirty Paths at Prep**:",
        *dirty_note,
        "",
        "## Dependency Diff (working tree at finalize vs. `_DEPS.json` at prep)",
        "",
        *diff_lines,
        "",
        f"## Blast Radius (working tree at finalize vs. git ref `{base_ref}`)",
        "",
        "```markdown",
        blast_body,
        "```",
    ]

    if args.handoff:
        handoff_proc = _run_codemap(
            ["handoff", "-no-save", "--ref", base_ref],
            cwd=blast_root,
            check=False,
        )
        handoff_body = (handoff_proc.stdout or handoff_proc.stderr).strip() or "(no handoff output)"
        out_lines.extend(
            ["", f"## Handoff (vs. git ref `{base_ref}`)", "", "```text", handoff_body, "```"]
        )

    finalize_path = ctx_dir / _FINALIZE_FILENAME
    finalize_path.write_text("\n".join(out_lines) + "\n", encoding="utf-8")
    print(finalize_path)
    return 0


def _cmd_passthrough(tool: str, extra: Sequence[str]) -> int:
    prefix = _PASSTHROUGH_MAP[tool]
    args = list(extra)
    if tool == "file":
        # ``codemap --file <path>`` consumes the immediately following token as
        # the file path, so hoist leading flags before ``--file``.
        leading_flags: list[str] = []
        rest: list[str] = []
        seen_target = False
        for token in args:
            if not seen_target and token.startswith("-"):
                leading_flags.append(token)
            else:
                seen_target = True
                rest.append(token)
        cmd = [_codemap_binary(), *leading_flags, *prefix, *rest]
    else:
        cmd = [_codemap_binary(), *prefix, *args]
    completed = subprocess.run(cmd, check=False)
    return completed.returncode


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)

    prep = sub.add_parser("prep", help="create _AGENTCTX_<uuid> with _TASK.md and _DEPS.json")
    prep.add_argument("directory", type=Path, help="target directory to index")
    prep.add_argument("--task-text", required=True, help="assigned task description")
    prep.add_argument("--task-solution", required=True, help="proposed solution plan")
    prep.add_argument("--file", action="append", default=[], help="optional file for `codemap --file`")
    prep.add_argument("--query", action="append", default=[], help="optional query for `codemap find`")
    prep.add_argument("--slim", action="store_true", help="strip `functions` from _DEPS.json")

    fin = sub.add_parser("finalize", help="diff deps vs baseline and record blast-radius")
    fin.add_argument("ctx_dir", type=Path, help="existing _AGENTCTX_<uuid> directory")
    fin.add_argument(
        "--ref",
        default=None,
        help="git base ref for blast-radius/handoff (defaults to starting HEAD at prep, else HEAD)",
    )
    fin.add_argument("--handoff", action="store_true", help="also include `codemap handoff -no-save`")

    for name in _PASSTHROUGH_MAP:
        sub.add_parser(
            name,
            add_help=False,
            help=f"pass args straight through to `codemap {' '.join(_PASSTHROUGH_MAP[name])}`",
        )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args, extra = parser.parse_known_args(list(argv) if argv is not None else None)
    if args.command == "prep":
        if extra:
            parser.error(f"unrecognized arguments: {' '.join(extra)}")
        return _cmd_prep(args)
    if args.command == "finalize":
        if extra:
            parser.error(f"unrecognized arguments: {' '.join(extra)}")
        return _cmd_finalize(args)
    return _cmd_passthrough(args.command, extra)


if __name__ == "__main__":
    raise SystemExit(main())
