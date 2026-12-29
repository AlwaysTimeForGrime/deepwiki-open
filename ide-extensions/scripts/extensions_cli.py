#!/usr/bin/env python3
"""Bootstrap, build, and bundle forked + private .vsix IDE extensions into Cerberus."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any

MANAGED_STATE_FILENAME = ".cerberus-extensions.json"


def build_archive_url(entry: dict[str, Any]) -> str:
    """Return pinned GitHub tarball URL for an extension manifest entry."""
    repo = str(entry.get("repo") or "").strip()
    commit = str(entry.get("commit") or "").strip()
    if not repo or not commit:
        raise ValueError("Extension manifest entry must define non-empty 'repo' and 'commit'")
    return f"https://github.com/{repo}/archive/{commit}.tar.gz"


def resolve_extension_source(
    entry: dict[str, Any],
    src_root: Path,
    local_overrides: dict[str, str],
) -> Path:
    """Resolve source checkout path, preferring .extensions/local.json overrides."""
    ext_id = str(entry.get("id") or "").strip()
    if ext_id and ext_id in local_overrides:
        override = str(local_overrides[ext_id]).strip()
        if override:
            return Path(override)
    dir_name = str(entry.get("dir") or ext_id).strip()
    if not dir_name:
        raise ValueError("Extension entry must specify 'dir' or 'id'")
    return src_root / dir_name


def _validate_zip_member(member: str) -> PurePosixPath | None:
    """Validate archive member path safely; reject traversal or absolute escapes."""
    if not member or member.endswith("/"):
        return None
    normalized = member.replace("\\", "/")
    if normalized.startswith("/") or (len(normalized) >= 2 and normalized[1] == ":"):
        raise ValueError(f"Unsafe absolute VSIX member path: {member}")
    posix = PurePosixPath(normalized)
    if ".." in posix.parts:
        raise ValueError(f"Unsafe VSIX path traversal member: {member}")
    return posix


def inspect_vsix_identity(vsix_path: Path) -> dict[str, str]:
    """Read <publisher>.<name> identity from extension/package.json inside a VSIX."""
    with zipfile.ZipFile(vsix_path, "r") as zf:
        for info in zf.infolist():
            _validate_zip_member(info.filename)
        try:
            raw_pkg = zf.read("extension/package.json")
        except KeyError as exc:
            raise ValueError(f"VSIX missing extension/package.json: {vsix_path}") from exc
    pkg = json.loads(raw_pkg.decode("utf-8"))
    publisher = str(pkg.get("publisher") or "").strip()
    name = str(pkg.get("name") or "").strip()
    version = str(pkg.get("version") or "0.0.0").strip()
    if not publisher or not name:
        raise ValueError(f"VSIX package.json missing publisher or name: {vsix_path}")
    return {"id": f"{publisher}.{name}", "version": version}


def unpack_vsix_to_extensions(vsix_path: Path, app_extensions_dir: Path) -> str:
    """Extract a .vsix extension/ payload safely into app_extensions_dir/<id>."""
    ident = inspect_vsix_identity(vsix_path)
    ext_id = ident["id"]
    dest_root = (app_extensions_dir / ext_id).resolve()
    if dest_root.exists():
        shutil.rmtree(dest_root)
    dest_root.mkdir(parents=True, exist_ok=True)

    with zipfile.ZipFile(vsix_path, "r") as zf:
        for info in zf.infolist():
            posix = _validate_zip_member(info.filename)
            if posix is None or not posix.parts or posix.parts[0] != "extension":
                continue
            rel_parts = posix.parts[1:]
            if not rel_parts:
                continue
            target = (dest_root / Path(*rel_parts)).resolve()
            if not target.is_relative_to(dest_root):
                raise ValueError(f"Zip target escapes destination: {info.filename}")
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info, "r") as src, target.open("wb") as dst:
                shutil.copyfileobj(src, dst)
    return ext_id


def sync_extensions(
    *,
    dist_dir: Path,
    private_dir: Path,
    app_extensions_dir: Path,
    include_private: bool = True,
    dry_run: bool = False,
) -> dict[str, list[str]]:
    """Sync built fork and private VSIX payloads into app_extensions_dir."""
    sources: list[Path] = []
    if dist_dir.is_dir():
        sources.extend(sorted(dist_dir.glob("*.vsix")))
    if include_private and private_dir.is_dir():
        sources.extend(sorted(private_dir.glob("*.vsix")))

    state_file = app_extensions_dir / MANAGED_STATE_FILENAME
    previous_managed: list[str] = []
    if state_file.exists():
        try:
            previous_managed = list(
                json.loads(state_file.read_text(encoding="utf-8")).get("managed", [])
            )
        except json.JSONDecodeError:
            previous_managed = []

    desired_by_id: dict[str, Path] = {}
    for vsix in sources:
        ident = inspect_vsix_identity(vsix)
        desired_by_id[ident["id"]] = vsix

    removed = [ext_id for ext_id in previous_managed if ext_id not in desired_by_id]
    installed = sorted(desired_by_id.keys())

    if not dry_run:
        app_extensions_dir.mkdir(parents=True, exist_ok=True)
        for ext_id in removed:
            stale_dir = app_extensions_dir / ext_id
            if stale_dir.exists():
                shutil.rmtree(stale_dir)
        for ext_id in installed:
            unpack_vsix_to_extensions(desired_by_id[ext_id], app_extensions_dir)
        state_file.write_text(
            json.dumps({"managed": installed}, indent=2) + "\n",
            encoding="utf-8",
        )

    return {"installed": installed, "removed": sorted(removed)}


def _load_manifest(manifest_path: Path) -> list[dict[str, Any]]:
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    entries = data.get("extensions", [])
    if not isinstance(entries, list):
        raise ValueError("manifest.json 'extensions' must be a list")
    return entries


def _load_local_overrides(ext_root: Path) -> dict[str, str]:
    local_file = ext_root / "local.json"
    if not local_file.exists():
        return {}
    data = json.loads(local_file.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(".extensions/local.json must be an object mapping extension id -> path")
    return {str(k): str(v) for k, v in data.items()}


def _default_app_extensions_dir(repo_root: Path) -> Path:
    vsc_root = Path(os.environ.get("CERBERUS_VSCODIUM_DIR", str(repo_root / ".vscodium")))
    return vsc_root / "VSCode-win32-x64" / "resources" / "app" / "extensions"


def _find_nvm_node_dir(version: str) -> Path | None:
    nvm_base = Path(
        os.environ.get("NVM_HOME")
        or Path.home() / "AppData" / "Local" / "Author Software" / "nvm"
    )
    for cand in [nvm_base / "installs" / f"v{version}", nvm_base / f"v{version}"]:
        if (cand / "node.exe").exists():
            return cand
    return None


def _run_shell_step(cmd: str, *, cwd: Path, node_dir: Path | None) -> None:
    env = os.environ.copy()
    if node_dir:
        path_val = f"{node_dir}{os.pathsep}{env.get('PATH', '')}"
        env["PATH"] = path_val
        env["Path"] = path_val
    res = subprocess.run(cmd, cwd=cwd, env=env, shell=True)
    if res.returncode != 0:
        raise RuntimeError(f"Command '{cmd}' failed in {cwd} (exit {res.returncode})")


def run_doctor(repo_root: Path, project_root: Path) -> int:
    ext_root = repo_root / ".extensions"
    private_dir = ext_root / "private"
    private_dir.mkdir(parents=True, exist_ok=True)
    manifest_entries = _load_manifest(project_root / "manifest.json")
    app_ext_dir = _default_app_extensions_dir(repo_root)
    private_vsix = sorted(private_dir.glob("*.vsix"))

    checks = [
        ("curl.exe", bool(shutil.which("curl.exe") or shutil.which("curl")), shutil.which("curl.exe") or shutil.which("curl") or "missing"),
        ("tar.exe", bool(shutil.which("tar.exe") or shutil.which("tar")), shutil.which("tar.exe") or shutil.which("tar") or "missing"),
        ("node", bool(shutil.which("node")), shutil.which("node") or "missing"),
        ("npm", bool(shutil.which("npm") or shutil.which("npm.cmd")), shutil.which("npm.cmd") or shutil.which("npm") or "missing"),
        ("private dir", private_dir.is_dir(), f"{private_dir} ({len(private_vsix)} .vsix staged)"),
        ("target app", app_ext_dir.is_dir(), str(app_ext_dir)),
    ]
    print(f"manifest entries: {len(manifest_entries)}")
    failed = False
    for label, ok, detail in checks:
        print(f"  [{'OK' if ok else 'WARN'}] {label.ljust(14)} {detail}")
        if label in {"curl.exe", "tar.exe", "node", "npm"} and not ok:
            failed = True
    return 1 if failed else 0


def run_bootstrap(repo_root: Path, project_root: Path, *, force: bool, dry_run: bool) -> int:
    ext_root = repo_root / ".extensions"
    src_root = ext_root / "src"
    private_dir = ext_root / "private"
    entries = _load_manifest(project_root / "manifest.json")
    local_overrides = _load_local_overrides(ext_root)

    if not dry_run:
        private_dir.mkdir(parents=True, exist_ok=True)

    if not entries:
        print(f"[ide-extensions:bootstrap] No extensions listed in {project_root / 'manifest.json'}")
        return 0

    for entry in entries:
        ext_id = str(entry.get("id") or entry.get("dir"))
        if ext_id in local_overrides:
            print(f"[ide-extensions:bootstrap] Skipping {ext_id} (local override -> {local_overrides[ext_id]})")
            continue
        url = build_archive_url(entry)
        dest = src_root / str(entry.get("dir") or ext_id)
        if not force and (dest / "package.json").exists():
            print(f"[ide-extensions:bootstrap] Already present at {dest}")
            continue
        print(f"[ide-extensions:bootstrap] {url} -> {dest}")
        if dry_run:
            continue
        if dest.exists() and force:
            shutil.rmtree(dest)
        dest.mkdir(parents=True, exist_ok=True)
        curl = subprocess.Popen(["curl.exe", "-fsSL", url], stdout=subprocess.PIPE)
        tar = subprocess.Popen(
            ["tar.exe", "-xz", "--strip-components=1", "-C", str(dest)],
            stdin=curl.stdout,
        )
        assert curl.stdout is not None
        curl.stdout.close()
        tar_rc = tar.wait()
        curl_rc = curl.wait()
        if curl_rc != 0 or tar_rc != 0:
            raise RuntimeError(f"bootstrap failed for {ext_id} (curl={curl_rc}, tar={tar_rc})")
        if not (dest / ".git").exists():
            subprocess.run(["git", "init", "-q"], cwd=dest, check=True)
            subprocess.run(["git", "config", "user.name", "Cerberus"], cwd=dest, check=True)
            subprocess.run(["git", "config", "user.email", "cerberus@local"], cwd=dest, check=True)
            subprocess.run(["git", "add", "-A"], cwd=dest, check=True)
            subprocess.run(["git", "commit", "-q", "-m", "chore: import upstream snapshot"], cwd=dest, check=True)
    return 0


def run_build(repo_root: Path, project_root: Path, *, dry_run: bool) -> int:
    ext_root = repo_root / ".extensions"
    src_root = ext_root / "src"
    dist_dir = ext_root / "dist"
    entries = _load_manifest(project_root / "manifest.json")
    local_overrides = _load_local_overrides(ext_root)

    if not entries:
        print(f"[ide-extensions:build] No extensions listed in {project_root / 'manifest.json'}")
        return 0

    for entry in entries:
        ext_id = str(entry.get("id") or entry.get("dir"))
        src_dir = resolve_extension_source(entry, src_root, local_overrides)
        if not (src_dir / "package.json").exists():
            raise FileNotFoundError(
                f"Extension source missing at {src_dir}. Run 'moon run ide-extensions:bootstrap' or set .extensions/local.json."
            )
        install_cmds = list(entry.get("installDependencies") or ["npm ci"])
        build_cmds = list(entry.get("buildCommands") or ["npm run package"])
        vsix_pattern = str(entry.get("vsixPattern") or "*.vsix")

        nvmrc = src_dir / ".nvmrc"
        node_dir = _find_nvm_node_dir(nvmrc.read_text(encoding="utf-8").strip().lstrip("v")) if nvmrc.exists() else None
        print(f"[ide-extensions:build] Building {ext_id} from {src_dir}")
        if dry_run:
            for cmd in [*install_cmds, *build_cmds]:
                print(f"  (dry-run) {cmd}")
            continue
        if not (src_dir / "node_modules").exists():
            for cmd in install_cmds:
                _run_shell_step(cmd, cwd=src_dir, node_dir=node_dir)
        for cmd in build_cmds:
            _run_shell_step(cmd, cwd=src_dir, node_dir=node_dir)

        matches = sorted(src_dir.glob(vsix_pattern), key=lambda p: p.stat().st_mtime, reverse=True)
        if not matches:
            raise FileNotFoundError(f"No built .vsix matching '{vsix_pattern}' found in {src_dir}")
        dist_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(matches[0], dist_dir / f"{ext_id}.vsix")
        print(f"[ide-extensions:build] Staged {dist_dir / f'{ext_id}.vsix'}")
    return 0


def run_sync(repo_root: Path, *, include_private: bool, dry_run: bool) -> int:
    ext_root = repo_root / ".extensions"
    dist_dir = ext_root / "dist"
    private_dir = ext_root / "private"
    app_ext_dir = _default_app_extensions_dir(repo_root)
    if not dry_run:
        private_dir.mkdir(parents=True, exist_ok=True)
    result = sync_extensions(
        dist_dir=dist_dir,
        private_dir=private_dir,
        app_extensions_dir=app_ext_dir,
        include_private=include_private,
        dry_run=dry_run,
    )
    prefix = "[ide-extensions:sync] (dry-run)" if dry_run else "[ide-extensions:sync]"
    print(f"{prefix} installed={result['installed']} removed={result['removed']}")
    return 0


def main(argv: list[str] | None = None) -> int:
    script_dir = Path(__file__).resolve().parent
    project_root = script_dir.parent
    repo_root = project_root.parent

    parser = argparse.ArgumentParser(description="Manage forked and private IDE extensions for Cerberus")
    parser.add_argument("command", choices=["doctor", "bootstrap", "build", "sync"])
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--no-private", action="store_true", help="Exclude .extensions/private/*.vsix during sync")
    args = parser.parse_args(argv)

    if args.command == "doctor":
        return run_doctor(repo_root, project_root)
    if args.command == "bootstrap":
        return run_bootstrap(repo_root, project_root, force=args.force, dry_run=args.dry_run)
    if args.command == "build":
        return run_build(repo_root, project_root, dry_run=args.dry_run)
    skip_priv = args.no_private or os.environ.get("CERBERUS_SKIP_PRIVATE_VSIX", "").strip() == "1"
    return run_sync(repo_root, include_private=not skip_priv, dry_run=args.dry_run)


if __name__ == "__main__":
    sys.exit(main())
