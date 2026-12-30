#!/usr/bin/env python3
"""Bootstrap, build, and bundle forked + private .vsix IDE extensions into Cerberus."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any

MANAGED_STATE_FILENAME = ".cerberus-extensions.json"
BUILD_STAMPS_FILENAME = ".build-stamps.json"

PYLANCE_HOST_GATE_CONDITIONS = (
    # 2026.4.101
    'if(i=u.config,!(["Visual Studio Code","Visual Studio Code - Insiders",'
    '"Visual Studio Code - Exploration"].includes(nq.env.appName)&&(hH(i,'
    'null!=(r=null==(n=require.main)?void 0:n.paths.map(e=>e+nQ('
    '"f70715b752c50649525efc24a1d133eb")))?r:[])||hH(i,[(0,nV.ej)('
    'nq.env.appRoot,nQ("9e4708daf438152c7e63cf9f3b24d92c"))]))))',
    # 2026.4.102 (renamed minified identifiers)
    'if(i=u.config,!(["Visual Studio Code","Visual Studio Code - Insiders",'
    '"Visual Studio Code - Exploration"].includes(nK.env.appName)&&(gH(i,'
    'null!=(r=null==(n=require.main)?void 0:n.paths.map(e=>e+n1('
    '"f70715b752c50649525efc24a1d133eb")))?r:[])||gH(i,[(0,nJ.ej)('
    'nK.env.appRoot,n1("9e4708daf438152c7e63cf9f3b24d92c"))]))))',
)
PYLANCE_HOST_GATE_BYPASS = "if(i=u.config,false)"

# Exact-match post-unpack transforms for private extensions, applied only to the local
# Cerberus build. Each entry is (relative path, old candidates, new bytes); exactly one
# candidate must match exactly once.
PRIVATE_EXTENSION_PATCHES: dict[str, list[tuple[str, tuple[str, ...], str]]] = {
    "ms-python.vscode-pylance": [
        ("dist/extension.bundle.js", PYLANCE_HOST_GATE_CONDITIONS, PYLANCE_HOST_GATE_BYPASS),
    ],
}


def apply_private_extension_patches(ext_id: str, extension_dir: Path) -> list[str]:
    """Apply hardcoded, fail-closed transforms to an unpacked private extension."""
    patched: list[str] = []
    for rel_path, old_candidates, new in PRIVATE_EXTENSION_PATCHES.get(ext_id, []):
        target = extension_dir / rel_path
        if not target.is_file():
            raise FileNotFoundError(f"Private extension patch target missing: {target}")
        text = target.read_bytes().decode("utf-8")
        matches = [old for old in old_candidates if text.count(old) == 1]
        if len(matches) != 1:
            found = sum(text.count(old) for old in old_candidates)
            raise ValueError(
                f"Pylance host gate pattern expected exactly once in {ext_id}/{rel_path}, found {found}. "
                "Update PRIVATE_EXTENSION_PATCHES for this extension version."
            )
        target.write_bytes(text.replace(matches[0], new, 1).encode("utf-8"))
        patched.append(rel_path)
    return patched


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


def resolve_binary_overlays(
    repo_root: Path,
    project_root: Path,
) -> dict[str, list[tuple[Path, str]]]:
    """Resolve manifest tool vsixOverlays into extension id -> [(source, dest_rel)]."""
    manifest_path = project_root / "manifest.json"
    if not manifest_path.is_file():
        return {}
    ext_root = repo_root / ".extensions"
    src_root = ext_root / "src"
    local_overrides = _load_local_overrides(ext_root)
    tools, _ = _load_manifest_doc(manifest_path)
    overlays: dict[str, list[tuple[Path, str]]] = {}
    for tool in tools:
        specs = tool.get("vsixOverlays") or []
        if not specs:
            continue
        src_dir = resolve_extension_source(tool, src_root, local_overrides)
        binary_rel = str(tool.get("binaryRelPath") or "").strip()
        if not binary_rel:
            raise ValueError(f"Tool '{tool.get('id') or tool.get('dir')}' has vsixOverlays but no binaryRelPath")
        binary_path = src_dir / binary_rel
        for spec in specs:
            ext_id = str(spec.get("extensionId") or "").strip()
            dest_rel = str(spec.get("destRelPath") or "").strip()
            if not ext_id or not dest_rel:
                raise ValueError("vsixOverlays entries require non-empty extensionId and destRelPath")
            overlays.setdefault(ext_id, []).append((binary_path, dest_rel))
    return overlays


def sync_extensions(
    *,
    dist_dir: Path,
    private_dir: Path,
    app_extensions_dir: Path,
    include_private: bool = True,
    dry_run: bool = False,
    binary_overlays: dict[str, list[tuple[Path, str]]] | None = None,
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
    patched: list[str] = []
    overlaid: list[str] = []

    if not dry_run:
        app_extensions_dir.mkdir(parents=True, exist_ok=True)
        for ext_id in removed:
            stale_dir = app_extensions_dir / ext_id
            if stale_dir.exists():
                shutil.rmtree(stale_dir)
        for ext_id in installed:
            unpack_vsix_to_extensions(desired_by_id[ext_id], app_extensions_dir)
            if apply_private_extension_patches(ext_id, app_extensions_dir / ext_id):
                patched.append(ext_id)
            for source_path, dest_rel in (binary_overlays or {}).get(ext_id, []):
                if not source_path.is_file():
                    raise FileNotFoundError(f"Binary overlay source missing for {ext_id}: {source_path}")
                dest_path = (app_extensions_dir / ext_id / dest_rel).resolve()
                ext_root = (app_extensions_dir / ext_id).resolve()
                if not dest_path.is_relative_to(ext_root):
                    raise ValueError(f"Binary overlay path escapes extension dir: {dest_rel}")
                dest_path.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source_path, dest_path)
                overlaid.append(ext_id)
        state_file.write_text(
            json.dumps({"managed": installed}, indent=2) + "\n",
            encoding="utf-8",
        )

    return {
        "installed": installed,
        "removed": sorted(removed),
        "patched": sorted(patched),
        "overlaid": sorted(set(overlaid)),
    }


def is_checkout_present(checkout_dir: Path) -> bool:
    """Return True if checkout_dir already holds a Node extension or Cargo workspace."""
    return (checkout_dir / "package.json").exists() or (checkout_dir / "Cargo.toml").exists()


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(1024 * 1024):
            h.update(chunk)
    return h.hexdigest()


def fingerprint_checkout(
    checkout_dir: Path,
    *,
    ignore_rel_paths: set[str] | None = None,
) -> str:
    """Return a deterministic content fingerprint for an extension/tool checkout."""
    if not is_checkout_present(checkout_dir):
        return "missing"

    ignored = {p.replace("\\", "/") for p in (ignore_rel_paths or set())}
    h = hashlib.sha256()

    if (checkout_dir / ".git").exists():
        head = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            check=False,
            cwd=checkout_dir,
            capture_output=True,
            text=True,
        )
        head_sha = head.stdout.strip() if head.returncode == 0 else "no-head"
        h.update(f"head:{head_sha}\n".encode())

        status = subprocess.run(
            ["git", "status", "--porcelain=v1", "-z"],
            check=False,
            cwd=checkout_dir,
            capture_output=True,
        )
        if status.returncode == 0:
            tokens = status.stdout.split(b"\0")
            i = 0
            entries: list[tuple[str, str]] = []
            while i < len(tokens):
                raw = tokens[i]
                i += 1
                if not raw:
                    continue
                line = raw.decode("utf-8", errors="surrogateescape")
                code = line[:2]
                rel = line[3:].replace("\\", "/")
                if code.startswith(("R", "C")) and i < len(tokens):
                    i += 1
                if rel in ignored or rel.endswith(".vsix"):
                    continue
                entries.append((code, rel))
            for code, rel in sorted(entries):
                h.update(f"status:{code}:{rel}\n".encode())
                target = checkout_dir / rel
                if target.is_file() and "D" not in code:
                    h.update(_sha256_file(target).encode("ascii"))
            return h.hexdigest()

    skip_dirs = {".git", "node_modules", "target", ".venv", ".vscode-test", "dist", "out", "__pycache__"}
    for path in sorted(checkout_dir.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(checkout_dir).as_posix()
        if any(part in skip_dirs for part in Path(rel).parts):
            continue
        if rel in ignored or rel.endswith(".vsix"):
            continue
        h.update(f"file:{rel}:{_sha256_file(path)}\n".encode())
    return h.hexdigest()


def _load_build_stamps(stamp_path: Path | None) -> dict[str, dict[str, str]]:
    if stamp_path is None or not stamp_path.exists():
        return {}
    try:
        data = json.loads(stamp_path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except json.JSONDecodeError:
        return {}


def _save_build_stamps(stamp_path: Path | None, stamps: dict[str, dict[str, str]]) -> None:
    if stamp_path is None:
        return
    stamp_path.parent.mkdir(parents=True, exist_ok=True)
    stamp_path.write_text(json.dumps(stamps, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _tool_component_hash(tool: dict[str, Any], src_dir: Path) -> str:
    payload = {
        "tool": tool,
        "src": fingerprint_checkout(src_dir),
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()


def _extension_component_hash(
    entry: dict[str, Any],
    src_dir: Path,
    *,
    bundled_tool_paths: list[Path],
) -> str:
    ignore_rels: set[str] = set()
    bundled: dict[str, str] = {}
    for p in sorted(bundled_tool_paths, key=lambda item: item.as_posix()):
        try:
            rel = p.relative_to(src_dir).as_posix()
        except ValueError:
            rel = p.name
        ignore_rels.add(rel)
        bundled[rel] = _sha256_file(p) if p.is_file() else "missing"

    payload = {
        "entry": entry,
        "src": fingerprint_checkout(src_dir, ignore_rel_paths=ignore_rels),
        "bundledTools": bundled,
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()


def _tool_copy_targets(
    tools: list[dict[str, Any]],
    *,
    extensions: list[dict[str, Any]],
    src_root: Path,
    local_overrides: dict[str, str],
) -> dict[str, list[Path]]:
    ext_by_id = {str(ext.get("id") or ""): ext for ext in extensions}
    by_ext: dict[str, list[Path]] = {}
    for tool in tools:
        for target in tool.get("copyTargets") or []:
            dest_rel = str(target.get("destRelPath") or "").strip()
            ext_id = str(target.get("extensionId") or "").strip()
            if ext_id and ext_id in ext_by_id:
                ext_dir = resolve_extension_source(ext_by_id[ext_id], src_root, local_overrides)
                key = ext_id
            else:
                ext_dir = src_root / str(target.get("extensionDir") or "")
                key = str(target.get("extensionDir") or "")
            if dest_rel and key:
                by_ext.setdefault(key, []).append(ext_dir / dest_rel)
    return by_ext


def _load_manifest_doc(manifest_path: Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    tools = data.get("tools", [])
    extensions = data.get("extensions", [])
    if not isinstance(tools, list) or not isinstance(extensions, list):
        raise ValueError("manifest.json 'tools' and 'extensions' must be lists")
    return tools, extensions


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
    path_prefixes: list[str] = []
    if node_dir:
        path_prefixes.append(str(node_dir))
    local_bin = cwd / "node_modules" / ".bin"
    if local_bin.is_dir():
        path_prefixes.append(str(local_bin))
    if path_prefixes:
        path_key = next((key for key in env if key.lower() == "path"), "PATH")
        path_value = env.get(path_key, "")
        for key in [key for key in env if key.lower() == "path"]:
            del env[key]
        seen: set[str] = set()
        deduped: list[str] = []
        for part in [*path_prefixes, *path_value.split(os.pathsep)]:
            if not part:
                continue
            norm = part.rstrip("\\/").lower()
            if norm in seen:
                continue
            seen.add(norm)
            deduped.append(part)
        env["PATH"] = os.pathsep.join(deduped)
    res = subprocess.run(cmd, check=False, cwd=cwd, env=env, shell=True)
    if res.returncode != 0:
        raise RuntimeError(f"Command '{cmd}' failed in {cwd} (exit {res.returncode})")


def build_cargo_tools(
    tools: list[dict[str, Any]],
    *,
    extensions: list[dict[str, Any]],
    src_root: Path,
    local_overrides: dict[str, str],
    dry_run: bool = False,
    stamps: dict[str, dict[str, str]] | None = None,
    force: bool = True,
) -> list[Path]:
    """Build Cargo-backed tools (e.g. pet.exe) and copy outputs into extension folders."""
    ext_by_id = {str(ext.get("id") or ""): ext for ext in extensions}
    copied_paths: list[Path] = []

    for tool in tools:
        tool_id = str(tool.get("id") or tool.get("dir"))
        src_dir = resolve_extension_source(tool, src_root, local_overrides)
        if not is_checkout_present(src_dir):
            raise FileNotFoundError(
                f"Tool source missing at {src_dir}. Run 'moon run ide-extensions:bootstrap' or set .extensions/local.json."
            )
        build_cmds = list(tool.get("buildCommands") or [])
        binary_rel = str(tool.get("binaryRelPath") or "").strip()
        if not binary_rel:
            raise ValueError(f"Tool '{tool_id}' missing binaryRelPath")

        binary_path = src_dir / binary_rel
        dest_targets: list[Path] = []
        for target in tool.get("copyTargets") or []:
            dest_rel = str(target.get("destRelPath") or "").strip()
            ext_id = str(target.get("extensionId") or "").strip()
            if ext_id and ext_id in ext_by_id:
                ext_dir = resolve_extension_source(ext_by_id[ext_id], src_root, local_overrides)
            else:
                ext_dir = src_root / str(target.get("extensionDir") or "")
            dest_targets.append(ext_dir / dest_rel)

        stamp_key = f"tool:{tool_id}"
        comp_hash = _tool_component_hash(tool, src_dir)
        prior = (stamps or {}).get(stamp_key, {})
        if (
            not force
            and not dry_run
            and prior.get("inputHash") == comp_hash
            and binary_path.is_file()
            and _sha256_file(binary_path) == prior.get("binarySha256")
            and all(dest.is_file() and _sha256_file(dest) == prior.get("binarySha256") for dest in dest_targets)
        ):
            print(f"[ide-extensions:build] Up-to-date tool {tool_id}")
            copied_paths.extend(dest_targets)
            continue

        print(f"[ide-extensions:build] Building tool {tool_id} from {src_dir}")
        if dry_run:
            for cmd in build_cmds:
                print(f"  (dry-run) {cmd}")
        else:
            for cmd in build_cmds:
                _run_shell_step(cmd, cwd=src_dir, node_dir=None)

        if not dry_run and not binary_path.exists():
            raise FileNotFoundError(f"Built tool binary not found at {binary_path}")

        for dest_path in dest_targets:
            if not dry_run:
                dest_path.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(binary_path, dest_path)
            copied_paths.append(dest_path)

        if not dry_run and stamps is not None and binary_path.is_file():
            stamps[stamp_key] = {
                "inputHash": comp_hash,
                "binarySha256": _sha256_file(binary_path),
            }

    return copied_paths


def run_doctor(repo_root: Path, project_root: Path) -> int:
    ext_root = repo_root / ".extensions"
    private_dir = ext_root / "private"
    private_dir.mkdir(parents=True, exist_ok=True)
    tools, extensions = _load_manifest_doc(project_root / "manifest.json")
    app_ext_dir = _default_app_extensions_dir(repo_root)
    private_vsix = sorted(private_dir.glob("*.vsix"))

    checks = [
        ("curl.exe", bool(shutil.which("curl.exe") or shutil.which("curl")), shutil.which("curl.exe") or shutil.which("curl") or "missing"),
        ("tar.exe", bool(shutil.which("tar.exe") or shutil.which("tar")), shutil.which("tar.exe") or shutil.which("tar") or "missing"),
        ("cargo", bool(shutil.which("cargo")), shutil.which("cargo") or "missing"),
        ("node", bool(shutil.which("node")), shutil.which("node") or "missing"),
        ("npm", bool(shutil.which("npm") or shutil.which("npm.cmd")), shutil.which("npm.cmd") or shutil.which("npm") or "missing"),
        ("bun", bool(shutil.which("bun") or shutil.which("bun.cmd")), shutil.which("bun.cmd") or shutil.which("bun") or "missing"),
        ("private dir", private_dir.is_dir(), f"{private_dir} ({len(private_vsix)} .vsix staged)"),
        ("target app", app_ext_dir.is_dir(), str(app_ext_dir)),
    ]
    print(f"manifest tools: {len(tools)}, extensions: {len(extensions)}")
    failed = False
    for label, ok, detail in checks:
        print(f"  [{'OK' if ok else 'WARN'}] {label.ljust(14)} {detail}")
        if label in {"curl.exe", "tar.exe", "cargo", "node", "npm", "bun"} and not ok:
            failed = True
    return 1 if failed else 0


def run_bootstrap(repo_root: Path, project_root: Path, *, force: bool, dry_run: bool) -> int:
    ext_root = repo_root / ".extensions"
    src_root = ext_root / "src"
    private_dir = ext_root / "private"
    tools, extensions = _load_manifest_doc(project_root / "manifest.json")
    all_entries = [*tools, *extensions]
    local_overrides = _load_local_overrides(ext_root)

    if not dry_run:
        private_dir.mkdir(parents=True, exist_ok=True)

    if not all_entries:
        print(f"[ide-extensions:bootstrap] No entries listed in {project_root / 'manifest.json'}")
        return 0

    for entry in all_entries:
        entry_id = str(entry.get("id") or entry.get("dir"))
        if entry_id in local_overrides:
            print(f"[ide-extensions:bootstrap] Skipping {entry_id} (local override -> {local_overrides[entry_id]})")
            continue
        url = build_archive_url(entry)
        dest = src_root / str(entry.get("dir") or entry_id)
        if not force and is_checkout_present(dest):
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
            raise RuntimeError(f"bootstrap failed for {entry_id} (curl={curl_rc}, tar={tar_rc})")
        if not (dest / ".git").exists():
            subprocess.run(["git", "init", "-q"], cwd=dest, check=True)
            subprocess.run(["git", "config", "user.name", "Cerberus"], cwd=dest, check=True)
            subprocess.run(["git", "config", "user.email", "cerberus@local"], cwd=dest, check=True)
            subprocess.run(["git", "add", "-A"], cwd=dest, check=True)
            subprocess.run(["git", "commit", "-q", "-m", "chore: import upstream snapshot"], cwd=dest, check=True)
    return 0


def run_build(repo_root: Path, project_root: Path, *, dry_run: bool, force: bool = False) -> int:
    ext_root = repo_root / ".extensions"
    src_root = ext_root / "src"
    dist_dir = ext_root / "dist"
    stamp_path = dist_dir / BUILD_STAMPS_FILENAME
    stamps = {} if force else _load_build_stamps(stamp_path)
    tools, extensions = _load_manifest_doc(project_root / "manifest.json")
    local_overrides = _load_local_overrides(ext_root)

    if not tools and not extensions:
        print(f"[ide-extensions:build] No entries listed in {project_root / 'manifest.json'}")
        return 0

    build_cargo_tools(
        tools,
        extensions=extensions,
        src_root=src_root,
        local_overrides=local_overrides,
        dry_run=dry_run,
        stamps=stamps,
        force=force,
    )

    copy_targets_by_ext = _tool_copy_targets(
        tools,
        extensions=extensions,
        src_root=src_root,
        local_overrides=local_overrides,
    )

    for entry in extensions:
        ext_id = str(entry.get("id") or entry.get("dir"))
        src_dir = resolve_extension_source(entry, src_root, local_overrides)
        if not is_checkout_present(src_dir):
            raise FileNotFoundError(
                f"Extension source missing at {src_dir}. Run 'moon run ide-extensions:bootstrap' or set .extensions/local.json."
            )
        dist_vsix = dist_dir / f"{ext_id}.vsix"
        bundled_paths = [
            *copy_targets_by_ext.get(ext_id, []),
            *copy_targets_by_ext.get(str(entry.get("dir") or ""), []),
        ]
        stamp_key = f"ext:{ext_id}"
        comp_hash = _extension_component_hash(entry, src_dir, bundled_tool_paths=bundled_paths)
        prior = stamps.get(stamp_key, {})
        if (
            not force
            and not dry_run
            and prior.get("inputHash") == comp_hash
            and dist_vsix.is_file()
            and _sha256_file(dist_vsix) == prior.get("vsixSha256")
        ):
            print(f"[ide-extensions:build] Up-to-date {ext_id}")
            continue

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
        shutil.copy2(matches[0], dist_vsix)
        stamps[stamp_key] = {
            "inputHash": comp_hash,
            "vsixSha256": _sha256_file(dist_vsix),
        }
        print(f"[ide-extensions:build] Staged {dist_vsix}")

    if not dry_run:
        _save_build_stamps(stamp_path, stamps)
    return 0


def compute_stage_fingerprint(
    stage: str,
    *,
    repo_root: Path,
    project_root: Path,
    include_private: bool = True,
) -> dict[str, Any]:
    """Compute a deterministic Moon fingerprint payload for bootstrap/build/sync."""
    ext_root = repo_root / ".extensions"
    src_root = ext_root / "src"
    dist_dir = ext_root / "dist"
    private_dir = ext_root / "private"
    local_file = ext_root / "local.json"
    local_overrides = _load_local_overrides(ext_root)
    local_sha = _sha256_file(local_file) if local_file.is_file() else "none"
    tools, extensions = _load_manifest_doc(project_root / "manifest.json")

    if stage == "bootstrap":
        entries = []
        for entry in [*tools, *extensions]:
            entry_id = str(entry.get("id") or entry.get("dir"))
            src_dir = resolve_extension_source(entry, src_root, local_overrides)
            entries.append(
                {
                    "id": entry_id,
                    "repo": entry.get("repo"),
                    "commit": entry.get("commit"),
                    "dir": str(src_dir),
                    "present": is_checkout_present(src_dir),
                }
            )
        return {"stage": "bootstrap", "localJson": local_sha, "entries": entries}

    if stage == "build":
        copy_targets_by_ext = _tool_copy_targets(
            tools,
            extensions=extensions,
            src_root=src_root,
            local_overrides=local_overrides,
        )
        tool_state = []
        ext_by_id = {str(ext.get("id") or ""): ext for ext in extensions}
        for tool in tools:
            tool_id = str(tool.get("id") or tool.get("dir"))
            src_dir = resolve_extension_source(tool, src_root, local_overrides)
            binary_rel = str(tool.get("binaryRelPath") or "").strip()
            binary_ok = (src_dir / binary_rel).is_file() if binary_rel else False
            copy_ok = True
            for target in tool.get("copyTargets") or []:
                dest_rel = str(target.get("destRelPath") or "").strip()
                ext_id = str(target.get("extensionId") or "").strip()
                ext_dir = (
                    resolve_extension_source(ext_by_id[ext_id], src_root, local_overrides)
                    if ext_id and ext_id in ext_by_id
                    else src_root / str(target.get("extensionDir") or "")
                )
                if not (ext_dir / dest_rel).is_file():
                    copy_ok = False
            tool_state.append(
                {
                    "id": tool_id,
                    "src": fingerprint_checkout(src_dir),
                    "outputsPresent": binary_ok and copy_ok,
                }
            )

        ext_state = []
        for entry in extensions:
            ext_id = str(entry.get("id") or entry.get("dir"))
            src_dir = resolve_extension_source(entry, src_root, local_overrides)
            bundled_paths = [
                *copy_targets_by_ext.get(ext_id, []),
                *copy_targets_by_ext.get(str(entry.get("dir") or ""), []),
            ]
            ignore_rels: set[str] = set()
            for p in bundled_paths:
                try:
                    ignore_rels.add(p.relative_to(src_dir).as_posix())
                except ValueError:
                    pass
            ext_state.append(
                {
                    "id": ext_id,
                    "src": fingerprint_checkout(src_dir, ignore_rel_paths=ignore_rels),
                    "vsixPresent": (dist_dir / f"{ext_id}.vsix").is_file(),
                }
            )

        return {
            "stage": "build",
            "localJson": local_sha,
            "tools": tool_state,
            "extensions": ext_state,
        }

    if stage == "sync":
        vsix_inputs: list[Path] = []
        if dist_dir.is_dir():
            vsix_inputs.extend(sorted(dist_dir.glob("*.vsix")))
        if include_private and private_dir.is_dir():
            vsix_inputs.extend(sorted(private_dir.glob("*.vsix")))

        source_digests = [
            {"file": p.relative_to(ext_root).as_posix(), "sha256": _sha256_file(p)}
            for p in vsix_inputs
        ]
        expected_ids = sorted(inspect_vsix_identity(p)["id"] for p in vsix_inputs)
        overlay_digests = []
        for ext_id, items in sorted(resolve_binary_overlays(repo_root, project_root).items()):
            for source_path, dest_rel in items:
                overlay_digests.append(
                    {
                        "extensionId": ext_id,
                        "destRelPath": dest_rel,
                        "source": str(source_path),
                        "sha256": _sha256_file(source_path) if source_path.is_file() else "missing",
                    }
                )
        app_ext_dir = _default_app_extensions_dir(repo_root)
        state_file = app_ext_dir / MANAGED_STATE_FILENAME
        installed_ok = False
        if state_file.is_file():
            try:
                recorded = json.loads(state_file.read_text(encoding="utf-8")).get("managed", [])
                installed_ok = sorted(recorded) == expected_ids and all(
                    (app_ext_dir / ext_id / "package.json").is_file() for ext_id in expected_ids
                )
            except json.JSONDecodeError:
                installed_ok = False
        return {
            "stage": "sync",
            "includePrivate": include_private,
            "sources": source_digests,
            "overlays": overlay_digests,
            "installedOk": installed_ok,
        }

    raise ValueError(f"Unknown fingerprint stage: {stage}")


def run_sync(
    repo_root: Path,
    *,
    include_private: bool,
    dry_run: bool,
    app_dir: Path | None = None,
    project_root: Path | None = None,
) -> int:
    ext_root = repo_root / ".extensions"
    dist_dir = ext_root / "dist"
    private_dir = ext_root / "private"
    project_root = project_root or (repo_root / "ide-extensions")
    app_ext_dir = (
        app_dir.resolve() / "resources" / "app" / "extensions"
        if app_dir is not None
        else _default_app_extensions_dir(repo_root)
    )
    if not dry_run:
        private_dir.mkdir(parents=True, exist_ok=True)
    result = sync_extensions(
        dist_dir=dist_dir,
        private_dir=private_dir,
        app_extensions_dir=app_ext_dir,
        include_private=include_private,
        dry_run=dry_run,
        binary_overlays=resolve_binary_overlays(repo_root, project_root),
    )
    prefix = "[ide-extensions:sync] (dry-run)" if dry_run else "[ide-extensions:sync]"
    print(
        f"{prefix} installed={result['installed']} removed={result['removed']} "
        f"patched={result['patched']} overlaid={result['overlaid']}"
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    script_dir = Path(__file__).resolve().parent
    project_root = script_dir.parent
    repo_root = project_root.parent

    parser = argparse.ArgumentParser(description="Manage forked and private IDE extensions for Cerberus")
    parser.add_argument("command", choices=["doctor", "bootstrap", "build", "sync", "fingerprint"])
    parser.add_argument("stage", nargs="?", choices=["bootstrap", "build", "sync"], help="Stage to fingerprint")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--no-private", action="store_true", help="Exclude .extensions/private/*.vsix during sync")
    parser.add_argument(
        "--app-dir",
        type=Path,
        default=None,
        help="Override target packaged app directory for sync (default: <vscodium>/VSCode-win32-x64)",
    )
    args = parser.parse_args(argv)

    skip_priv = args.no_private or os.environ.get("CERBERUS_SKIP_PRIVATE_VSIX", "").strip() == "1"
    if args.command == "doctor":
        return run_doctor(repo_root, project_root)
    if args.command == "bootstrap":
        return run_bootstrap(repo_root, project_root, force=args.force, dry_run=args.dry_run)
    if args.command == "build":
        return run_build(repo_root, project_root, dry_run=args.dry_run, force=args.force)
    if args.command == "fingerprint":
        if not args.stage:
            parser.error("'fingerprint' requires a stage (bootstrap, build, or sync)")
        payload = compute_stage_fingerprint(
            args.stage,
            repo_root=repo_root,
            project_root=project_root,
            include_private=not skip_priv,
        )
        print(json.dumps(payload, sort_keys=True))
        return 0
    return run_sync(
        repo_root,
        include_private=not skip_priv,
        dry_run=args.dry_run,
        app_dir=args.app_dir,
        project_root=project_root,
    )


if __name__ == "__main__":
    sys.exit(main())
