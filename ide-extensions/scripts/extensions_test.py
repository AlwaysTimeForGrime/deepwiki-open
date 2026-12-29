"""Unit tests for ide-extensions manifest, VSIX inspection, and sync lifecycle."""

import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from extensions_cli import (
    MANAGED_STATE_FILENAME,
    build_archive_url,
    build_cargo_tools,
    inspect_vsix_identity,
    is_checkout_present,
    resolve_extension_source,
    sync_extensions,
)


def _write_synthetic_vsix(
    vsix_path: Path,
    *,
    publisher: str,
    name: str,
    version: str = "1.0.0",
    extra_files: dict[str, bytes] | None = None,
    raw_members: dict[str, bytes] | None = None,
) -> None:
    vsix_path.parent.mkdir(parents=True, exist_ok=True)
    manifest = {
        "publisher": publisher,
        "name": name,
        "version": version,
        "main": "./dist/extension.js",
    }
    with zipfile.ZipFile(vsix_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("extension/package.json", json.dumps(manifest))
        zf.writestr("extension/dist/extension.js", b"console.log('ok');")
        for rel, data in (extra_files or {}).items():
            zf.writestr(f"extension/{rel}", data)
        for member, data in (raw_members or {}).items():
            zf.writestr(member, data)


class IdeExtensionsTests(unittest.TestCase):
    def test_build_archive_url_formats_and_validates(self) -> None:
        url = build_archive_url({"repo": "cerberus/vscode-python", "commit": "abc1234"})
        self.assertEqual(
            url, "https://github.com/cerberus/vscode-python/archive/abc1234.tar.gz"
        )
        with self.assertRaises(ValueError):
            build_archive_url({"repo": "", "commit": "abc"})
        with self.assertRaises(ValueError):
            build_archive_url({"repo": "cerberus/vscode-python", "commit": ""})

    def test_resolve_extension_source_prefers_local_override(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src_root = root / ".extensions" / "src"
            local_dir = root / "local-checkout"
            local_dir.mkdir(parents=True)
            entry = {
                "id": "ms-python.vscode-python-envs",
                "dir": "vscode-python-environments",
            }
            self.assertEqual(
                resolve_extension_source(entry, src_root, {}),
                src_root / "vscode-python-environments",
            )
            self.assertEqual(
                resolve_extension_source(
                    entry,
                    src_root,
                    {"ms-python.vscode-python-envs": str(local_dir)},
                ),
                local_dir,
            )

    def test_inspect_vsix_identity_reads_id_and_rejects_zip_slip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            good = root / "good.vsix"
            _write_synthetic_vsix(good, publisher="ms-python", name="vscode-pylance", version="2026.1.0")
            ident = inspect_vsix_identity(good)
            self.assertEqual(ident["id"], "ms-python.vscode-pylance")
            self.assertEqual(ident["version"], "2026.1.0")

            bad = root / "bad.vsix"
            _write_synthetic_vsix(
                bad,
                publisher="ms-python",
                name="evil",
                raw_members={"extension/../../escape.txt": b"nope"},
            )
            with self.assertRaises(ValueError):
                inspect_vsix_identity(bad)

    def test_sync_extensions_unpacks_forks_and_private_and_cleans_stale(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dist_dir = root / ".extensions" / "dist"
            private_dir = root / ".extensions" / "private"
            app_ext_dir = root / ".vscodium" / "VSCode-win32-x64" / "resources" / "app" / "extensions"

            # Pre-existing built-in extensions must stay untouched
            builtin = app_ext_dir / "cerberus-ide"
            builtin.mkdir(parents=True)
            (builtin / "package.json").write_text('{"name":"cerberus-ide"}', encoding="utf-8")

            fork_vsix = dist_dir / "ms-python.vscode-python-envs.vsix"
            priv_vsix = private_dir / "ms-python.vscode-pylance-2026.1.0.vsix"
            _write_synthetic_vsix(fork_vsix, publisher="ms-python", name="vscode-python-envs")
            _write_synthetic_vsix(priv_vsix, publisher="ms-python", name="vscode-pylance")

            dry = sync_extensions(
                dist_dir=dist_dir,
                private_dir=private_dir,
                app_extensions_dir=app_ext_dir,
                include_private=True,
                dry_run=True,
            )
            self.assertEqual(
                dry["installed"],
                ["ms-python.vscode-pylance", "ms-python.vscode-python-envs"],
            )
            self.assertFalse((app_ext_dir / "ms-python.vscode-python-envs").exists())

            first = sync_extensions(
                dist_dir=dist_dir,
                private_dir=private_dir,
                app_extensions_dir=app_ext_dir,
                include_private=True,
                dry_run=False,
            )
            self.assertEqual(
                sorted(first["installed"]),
                ["ms-python.vscode-pylance", "ms-python.vscode-python-envs"],
            )
            self.assertTrue((app_ext_dir / "ms-python.vscode-python-envs" / "dist" / "extension.js").exists())
            self.assertTrue((app_ext_dir / "ms-python.vscode-pylance" / "package.json").exists())
            self.assertTrue((builtin / "package.json").exists())

            state = json.loads((app_ext_dir / MANAGED_STATE_FILENAME).read_text(encoding="utf-8"))
            self.assertEqual(sorted(state["managed"]), ["ms-python.vscode-pylance", "ms-python.vscode-python-envs"])

            # Re-sync with include_private=False removes private extension cleanly, preserving fork + built-ins
            second = sync_extensions(
                dist_dir=dist_dir,
                private_dir=private_dir,
                app_extensions_dir=app_ext_dir,
                include_private=False,
                dry_run=False,
            )
            self.assertEqual(second["removed"], ["ms-python.vscode-pylance"])
            self.assertFalse((app_ext_dir / "ms-python.vscode-pylance").exists())
            self.assertTrue((app_ext_dir / "ms-python.vscode-python-envs").exists())
            self.assertTrue((builtin / "package.json").exists())

    def test_cargo_tool_copy_targets_and_checkout_detection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src_root = root / ".extensions" / "src"
            pet_dir = src_root / "python-environment-tools"
            (pet_dir / "target" / "release").mkdir(parents=True)
            (pet_dir / "Cargo.toml").write_text("[package]\nname='pet'\n", encoding="utf-8")
            (pet_dir / "target" / "release" / "pet.exe").write_bytes(b"PETBIN")

            ext_bin_a = src_root / "vscode-python" / "python-env-tools" / "bin" / "pet.exe"
            ext_bin_b = root / "custom-envs" / "python-env-tools" / "bin" / "pet.exe"
            (root / "custom-envs").mkdir(parents=True)

            self.assertTrue(is_checkout_present(pet_dir))
            self.assertFalse(is_checkout_present(root / "missing"))

            tool_entry = {
                "id": "python-environment-tools",
                "dir": "python-environment-tools",
                "buildCommands": [],
                "binaryRelPath": "target/release/pet.exe",
                "copyTargets": [
                    {"extensionDir": "vscode-python", "destRelPath": "python-env-tools/bin/pet.exe"},
                    {"extensionId": "ms-python.vscode-python-envs", "destRelPath": "python-env-tools/bin/pet.exe"},
                ],
            }
            extensions = [
                {"id": "ms-python.python", "dir": "vscode-python"},
                {"id": "ms-python.vscode-python-envs", "dir": "vscode-python-environments"},
            ]
            overrides = {"ms-python.vscode-python-envs": str(root / "custom-envs")}

            copied = build_cargo_tools(
                [tool_entry],
                extensions=extensions,
                src_root=src_root,
                local_overrides=overrides,
                dry_run=False,
            )
            self.assertEqual(len(copied), 2)
            self.assertEqual(ext_bin_a.read_bytes(), b"PETBIN")
            self.assertEqual(ext_bin_b.read_bytes(), b"PETBIN")


if __name__ == "__main__":
    unittest.main()
