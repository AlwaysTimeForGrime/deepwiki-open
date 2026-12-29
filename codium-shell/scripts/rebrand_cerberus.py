#!/usr/bin/env python3
"""Rebrand the local VSCodium build tree to Cerberus and sync brand assets."""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import uuid
from pathlib import Path
from typing import Any

CERBERUS_NAMESPACE = uuid.uuid5(uuid.NAMESPACE_DNS, "cerberus.local")


def _cerberus_guid(key: str, *, inno_braces: bool = True) -> str:
    raw = str(uuid.uuid5(CERBERUS_NAMESPACE, key)).upper()
    return f"{{{{{raw}}}}}" if inno_braces else raw


STABLE_PRODUCT_FIELDS: dict[str, str] = {
    "nameShort": "Cerberus",
    "nameLong": "Cerberus",
    "applicationName": "cerberus",
    "dataFolderName": ".cerberus",
    "linuxIconName": "cerberus",
    "urlProtocol": "cerberus",
    "serverApplicationName": "cerberus-server",
    "serverDataFolderName": ".cerberus-server",
    "darwinBundleIdentifier": "com.cerberus.ide",
    "win32AppUserModelId": "Cerberus.Cerberus",
    "win32DirName": "Cerberus",
    "win32MutexName": "cerberus",
    "win32NameVersion": "Cerberus",
    "win32RegValueName": "Cerberus",
    "win32ShellNameShort": "Cerberus",
    "win32AppId": _cerberus_guid("win32AppId"),
    "win32x64AppId": _cerberus_guid("win32x64AppId"),
    "win32arm64AppId": _cerberus_guid("win32arm64AppId"),
    "win32UserAppId": _cerberus_guid("win32UserAppId"),
    "win32x64UserAppId": _cerberus_guid("win32x64UserAppId"),
    "win32arm64UserAppId": _cerberus_guid("win32arm64UserAppId"),
    "tunnelApplicationName": "cerberus-tunnel",
    "win32TunnelServiceMutex": "cerberus-tunnelservice",
    "win32TunnelMutex": "cerberus-tunnel",
    "win32ContextMenu.x64.clsid": _cerberus_guid("win32ContextMenu.x64", inno_braces=False),
    "win32ContextMenu.arm64.clsid": _cerberus_guid("win32ContextMenu.arm64", inno_braces=False),
}


def _upsert_setpath(block: str, key: str, value: str, *, anchor: str | None = None) -> str:
    pattern = re.compile(
        rf'^([ \t]*)setpath "product" "{re.escape(key)}" ".*"$',
        re.MULTILINE,
    )
    replacement_line = f'  setpath "product" "{key}" "{value}"'
    if pattern.search(block):
        return pattern.sub(lambda m: f'{m.group(1)}setpath "product" "{key}" "{value}"', block)
    if anchor:
        anchor_re = re.compile(
            rf'^([ \t]*)setpath "product" "{re.escape(anchor)}" ".*"$',
            re.MULTILINE,
        )
        m = anchor_re.search(block)
        if m:
            line = f'{m.group(1)}setpath "product" "{key}" "{value}"'
            return anchor_re.sub(lambda mm: f"{mm.group(0)}\n{line}", block, count=1)
    return block + replacement_line + "\n"


def rebrand_prepare_vscode(text: str) -> str:
    """Rewrite stable VSCodium metadata and branding rules in prepare_vscode.sh."""
    next_text = text

    url_replacements = {
        "https://github.com/VSCodium/vscodium/blob/master/LICENSE": "https://cerberus.local/license",
        "https://github.com/VSCodium/vscodium/issues/new": "https://cerberus.local/issues/new",
        "https://raw.githubusercontent.com/VSCodium/versions/refs/heads/master": "",
        "https://raw.githubusercontent.com/EclipseFdn/publish-extensions/refs/heads/master/extension-control/extensions.json": "",
        "https://github.com/VSCodium/vscodium/releases": "",
        "https://github.com/VSCodium/vscodium-insiders/releases": "",
        "https://github.com/VSCodium/vscodium#download-install": "https://cerberus.local/install",
        "https://github.com/VSCodium/vscodium/graphs/contributors": "https://cerberus.local",
        "https://vscodium.com/img/vscodium.png": "https://cerberus.local/cerberus.png",
        "https://vscodium.com": "https://cerberus.local",
    }
    for old, new in url_replacements.items():
        next_text = next_text.replace(old, new)

    # Update product.json stable branch inside `if [[ "${VSCODE_QUALITY}" == "insider" ]]; then ... else ... fi`
    quality_block = re.search(
        r'(if \[\[ "\$\{VSCODE_QUALITY\}" == "insider" \]\]; then(?:(?!^\s*fi\b).)*?setpath "product" "nameShort".*?^\s*else\s*\r?\n)(.*?)(^\s*fi\b)',
        next_text,
        re.DOTALL | re.MULTILINE,
    )
    if quality_block:
        else_body = quality_block.group(2)
        for key, value in STABLE_PRODUCT_FIELDS.items():
            anchor = "applicationName" if key == "dataFolderName" else None
            else_body = _upsert_setpath(else_body, key, value, anchor=anchor)
        next_text = (
            next_text[: quality_block.start(2)]
            + else_body
            + next_text[quality_block.end(2) :]
        )

    replacements = [
        ("VSCodium Team", "Cerberus Team"),
        ("VSCodium - Insiders", "Cerberus - Insiders"),
        ("VSCodium", "Cerberus"),
        ("s/code-oss/codium/", "s/code-oss/cerberus/"),
        ("s/code-oss/codium-insiders/", "s/code-oss/cerberus-insiders/"),
    ]
    for old, new in replacements:
        next_text = next_text.replace(old, new)

    if "ForceImportBeforeCppProps" not in next_text:
        preinstall_re = re.compile(r"^([ \t]*)(node build/npm/preinstall\.ts\b.*)$", re.MULTILINE)
        if preinstall_re.search(next_text):
            next_text = preinstall_re.sub(
                lambda m: (
                    f'{m.group(1)}if [[ "${{OS_NAME}}" == "windows" && -f "../build/windows/no_spectre.props" ]]; then\n'
                    f'{m.group(1)}  export ForceImportBeforeCppProps="$( cygpath -w "$( cd .. && pwd )/build/windows/no_spectre.props" )"\n'
                    f"{m.group(1)}fi\n\n"
                    f"{m.group(1)}{m.group(2)}"
                ),
                next_text,
                count=1,
            )

    if "node_modules/node-pty/scripts/post-install.js" not in next_text:
        npm_ci_loop_re = re.compile(
            r"(^[ \t]*for i in \{1\.\.5\}; do\b.*?npm ci.*?^[ \t]*done)([ \t]*$)",
            re.DOTALL | re.MULTILINE,
        )
        if npm_ci_loop_re.search(next_text):
            next_text = npm_ci_loop_re.sub(
                lambda m: (
                    f"{m.group(1)}{m.group(2)}\n\n"
                    'if [[ "${OS_NAME}" == "windows" && -f "node_modules/node-pty/scripts/post-install.js" ]]; then\n'
                    '  npm_config_arch="${VSCODE_ARCH:-x64}" node node_modules/node-pty/scripts/post-install.js\n'
                    "fi"
                ),
                next_text,
                count=1,
            )

    return next_text


def rebrand_dev_build(text: str) -> str:
    """Replace broad rm -rf cleanup globs in dev/build.sh with build-root-scoped cleanup."""
    next_text = re.sub(
        r"^([ \t]*)rm -rf vscode-\* VSCode-\*[ \t]*$",
        r'\1rm -rf "vscode-${VSCODE_QUALITY}" "vscode-${VSCODE_QUALITY}-min" vscode-insiders*',
        text,
        flags=re.MULTILINE,
    )
    next_text = re.sub(
        r"^([ \t]*)rm -rf vscode\* VSCode\*[ \t]*$",
        r'\1rm -rf vscode "vscode-${VSCODE_QUALITY}" "vscode-${VSCODE_QUALITY}-min" vscode-insiders*',
        next_text,
        flags=re.MULTILINE,
    )
    return next_text


def rebrand_dev_build_sh(text: str) -> str:
    """Update default environment variables and scoped cleanup in dev/build.sh for Cerberus."""
    next_text = text
    next_text = re.sub(
        r'^export APP_NAME=".*"$', 'export APP_NAME="Cerberus"', next_text, flags=re.MULTILINE
    )
    next_text = re.sub(
        r'^export ASSETS_REPOSITORY=".*"$',
        'export ASSETS_REPOSITORY="cerberus/cerberus"',
        next_text,
        flags=re.MULTILINE,
    )
    next_text = re.sub(
        r'^export BINARY_NAME=".*"$',
        'export BINARY_NAME="cerberus"',
        next_text,
        flags=re.MULTILINE,
    )
    next_text = re.sub(
        r'^export GH_REPO_PATH=".*"$',
        'export GH_REPO_PATH="cerberus/cerberus"',
        next_text,
        flags=re.MULTILINE,
    )
    next_text = re.sub(
        r'^export ORG_NAME=".*"$', 'export ORG_NAME="Cerberus"', next_text, flags=re.MULTILINE
    )
    if 'export DISABLE_UPDATE="yes"' not in next_text:
        next_text = re.sub(
            r'^(export ORG_NAME="Cerberus"\r?\n)',
            r'\1export DISABLE_UPDATE="yes"\n',
            next_text,
            count=1,
            flags=re.MULTILINE,
        )
    return rebrand_dev_build(next_text)


def rebrand_utils_sh(text: str) -> str:
    """Update fallback defaults in utils.sh."""
    next_text = text
    next_text = re.sub(
        r'^APP_NAME="\$\{APP_NAME:-[^}]+\}"$',
        'APP_NAME="${APP_NAME:-Cerberus}"',
        next_text,
        flags=re.MULTILINE,
    )
    next_text = re.sub(
        r'^ASSETS_REPOSITORY="\$\{ASSETS_REPOSITORY:-[^}]+\}"$',
        'ASSETS_REPOSITORY="${ASSETS_REPOSITORY:-cerberus/cerberus}"',
        next_text,
        flags=re.MULTILINE,
    )
    next_text = re.sub(
        r'^BINARY_NAME="\$\{BINARY_NAME:-[^}]+\}"$',
        'BINARY_NAME="${BINARY_NAME:-cerberus}"',
        next_text,
        flags=re.MULTILINE,
    )
    next_text = re.sub(
        r'^GH_REPO_PATH="\$\{GH_REPO_PATH:-[^}]+\}"$',
        'GH_REPO_PATH="${GH_REPO_PATH:-cerberus/cerberus}"',
        next_text,
        flags=re.MULTILINE,
    )
    next_text = re.sub(
        r'^ORG_NAME="\$\{ORG_NAME:-[^}]+\}"$',
        'ORG_NAME="${ORG_NAME:-Cerberus}"',
        next_text,
        flags=re.MULTILINE,
    )
    return next_text


def rebrand_build_cli_sh(text: str) -> str:
    """Disable VSCodium update/download endpoints in the Rust CLI wrapper."""
    next_text = re.sub(
        r'^([ \t]*)export VSCODE_CLI_UPDATE_ENDPOINT=".*"$',
        r'\1export VSCODE_CLI_UPDATE_ENDPOINT=""',
        text,
        flags=re.MULTILINE,
    )
    next_text = re.sub(
        r'^([ \t]*)export VSCODE_CLI_DOWNLOAD_ENDPOINT=".*"$',
        r'\1export VSCODE_CLI_DOWNLOAD_ENDPOINT=""',
        next_text,
        flags=re.MULTILINE,
    )
    return next_text


def rebrand_visual_elements_manifest(text: str) -> str:
    """Set Windows Start Menu tile color and label to Cerberus."""
    next_text = re.sub(r'BackgroundColor="[^"]+"', 'BackgroundColor="#141416"', text)
    next_text = re.sub(r'ShortDisplayName="[^"]+"', 'ShortDisplayName="Cerberus"', next_text)
    return next_text


def rebrand_linux_desktop(text: str) -> str:
    """Clean VSCodium keywords in Linux desktop entries."""
    next_text = text.replace("Keywords=vscodium;codium;vscode;", "Keywords=cerberus;vscode;")
    next_text = next_text.replace("vscodium", "cerberus")
    next_text = next_text.replace("VSCodium", "Cerberus")
    return next_text


def rebrand_linux_appdata(text: str) -> str:
    """Update VSCodium text and URLs in Linux appdata metadata."""
    next_text = text.replace("https://vscodium.com", "https://cerberus.local")
    next_text = next_text.replace("https://github.com/VSCodium/vscodium", "https://cerberus.local")
    next_text = next_text.replace("VSCodium", "Cerberus")
    next_text = next_text.replace("vscodium", "cerberus")
    return next_text


def clear_extension_control_url(text: str) -> str:
    """Clear Open VSX controlUrl in built product.json so bundled Microsoft VSIXs stay enabled."""
    data = json.loads(text)
    gallery = data.get("extensionsGallery")
    if not isinstance(gallery, dict) or not gallery.get("controlUrl"):
        return text
    gallery["controlUrl"] = ""
    return json.dumps(data, indent=2) + "\n"


def reset_vscode_checkout(vscode_dir: Path, *, dry_run: bool = False) -> bool:
    """Reset modified tracked VS Code sources back to HEAD while keeping node_modules."""
    if not (vscode_dir / ".git").exists():
        return False
    status = subprocess.run(
        ["git", "status", "--porcelain"],
        cwd=vscode_dir,
        check=True,
        capture_output=True,
        text=True,
    )
    if not status.stdout.strip():
        return False
    if dry_run:
        return True
    subprocess.run(["git", "reset", "-q", "--hard", "HEAD"], cwd=vscode_dir, check=True)
    subprocess.run(
        ["git", "clean", "-fd", "-q", "-e", "node_modules", "-e", ".build", "-e", "build/node_modules"],
        cwd=vscode_dir,
        check=True,
    )
    return True


def _write_if_changed(path: Path, content: str, *, dry_run: bool) -> bool:
    current = path.read_text(encoding="utf-8")
    raw_bytes = path.read_bytes()
    target_bytes = content.encode("utf-8")
    if current == content and raw_bytes == target_bytes:
        return False
    if not dry_run:
        with path.open("w", encoding="utf-8", newline="\n") as handle:
            handle.write(content)
    return True


def apply_rebrand(
    vscodium_dir: Path,
    brand_dir: Path,
    *,
    dry_run: bool = False,
    reset_vscode: bool = False,
    app_dir: Path | None = None,
) -> dict[str, Any]:
    """Apply all Cerberus rebranding transforms and asset overlays to vscodium_dir."""
    prepare_path = vscodium_dir / "prepare_vscode.sh"
    if not prepare_path.exists():
        raise FileNotFoundError(f"VSCodium prepare_vscode.sh not found at {vscodium_dir}")
    if not brand_dir.is_dir():
        raise FileNotFoundError(f"Cerberus brand asset directory not found: {brand_dir}")

    target_app_dir = app_dir if app_dir is not None else (vscodium_dir / "VSCode-win32-x64")

    transforms: list[tuple[Path, Any]] = [
        (prepare_path, rebrand_prepare_vscode),
        (vscodium_dir / "dev" / "build.sh", rebrand_dev_build_sh),
        (vscodium_dir / "utils.sh", rebrand_utils_sh),
        (vscodium_dir / "build_cli.sh", rebrand_build_cli_sh),
        (vscodium_dir / "announcements-extra.json", lambda _: "[]\n"),
        (
            vscodium_dir / "src" / "stable" / "resources" / "win32" / "VisualElementsManifest.xml",
            rebrand_visual_elements_manifest,
        ),
        (
            vscodium_dir / "src" / "stable" / "resources" / "linux" / "code.desktop",
            rebrand_linux_desktop,
        ),
        (
            vscodium_dir / "src" / "stable" / "resources" / "linux" / "code-url-handler.desktop",
            rebrand_linux_desktop,
        ),
        (
            vscodium_dir / "src" / "stable" / "resources" / "linux" / "code.appdata.xml",
            rebrand_linux_appdata,
        ),
        (
            target_app_dir / "resources" / "app" / "product.json",
            clear_extension_control_url,
        ),
    ]

    updated_files = 0
    for target_path, fn in transforms:
        if target_path.exists():
            next_text = fn(target_path.read_text(encoding="utf-8"))
            if _write_if_changed(target_path, next_text, dry_run=dry_run):
                updated_files += 1

    stable_root = vscodium_dir / "src" / "stable"
    copied_assets = 0
    for src_file in sorted(p for p in brand_dir.rglob("*") if p.is_file()):
        rel = src_file.relative_to(brand_dir)
        dest = stable_root / rel
        if not dry_run:
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_file, dest)
        copied_assets += 1

    patches_dir = brand_dir.parent / "patches"
    if patches_dir.is_dir():
        for patch_file in sorted(p for p in patches_dir.rglob("*") if p.is_file()):
            rel = patch_file.relative_to(patches_dir)
            dest = vscodium_dir / "patches" / rel
            if not dry_run:
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(patch_file, dest)
            copied_assets += 1

    no_spectre_src = brand_dir.parent / "no_spectre.props"
    if no_spectre_src.is_file():
        no_spectre_dest = vscodium_dir / "build" / "windows" / "no_spectre.props"
        if not dry_run:
            no_spectre_dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(no_spectre_src, no_spectre_dest)
        copied_assets += 1

    reset_done = False
    if reset_vscode:
        reset_done = reset_vscode_checkout(vscodium_dir / "vscode", dry_run=dry_run)

    return {
        "updated_files": updated_files,
        "copied_assets": copied_assets,
        "reset_vscode": reset_done,
    }


def _default_vscodium_dir(repo_root: Path) -> Path:
    in_repo = repo_root / ".vscodium"
    if in_repo.exists():
        return in_repo
    sibling = repo_root.parent / "vscodium"
    return sibling if sibling.exists() else in_repo


def main(argv: list[str] | None = None) -> int:
    script_dir = Path(__file__).resolve().parent
    project_root = script_dir.parent
    repo_root = project_root.parent

    parser = argparse.ArgumentParser(description="Rebrand VSCodium build tree to Cerberus")
    parser.add_argument("--vscodium-dir", type=Path, default=_default_vscodium_dir(repo_root))
    parser.add_argument("--brand-dir", type=Path, default=project_root / "overlays" / "brand")
    parser.add_argument("--app-dir", type=Path, default=None, help="Override packaged app directory for product.json branding")
    parser.add_argument("--reset-vscode", action="store_true", help="Reset .vscodium/vscode to clean HEAD")
    parser.add_argument("--dry-run", action="store_true", help="Report actions without modifying files")
    args = parser.parse_args(argv)

    result = apply_rebrand(
        args.vscodium_dir.resolve(),
        args.brand_dir.resolve(),
        dry_run=args.dry_run,
        reset_vscode=args.reset_vscode,
        app_dir=args.app_dir.resolve() if args.app_dir is not None else None,
    )
    prefix = "[codium-shell:rebrand] (dry-run)" if args.dry_run else "[codium-shell:rebrand]"
    print(
        f"{prefix} updated_files={result['updated_files']} "
        f"copied_assets={result['copied_assets']} reset_vscode={result['reset_vscode']}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
