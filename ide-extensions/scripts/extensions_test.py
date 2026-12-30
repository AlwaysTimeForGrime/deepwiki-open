"""Unit tests for ide-extensions manifest, VSIX inspection, and sync lifecycle."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

from extensions_cli import (
    BUILD_STAMPS_FILENAME,
    MANAGED_STATE_FILENAME,
    _run_shell_step,
    build_archive_url,
    build_cargo_tools,
    compute_stage_fingerprint,
    fingerprint_checkout,
    inspect_vsix_identity,
    is_checkout_present,
    resolve_extension_source,
    run_build,
    run_sync,
    sync_extensions,
)

PYLANCE_GATE_CONDITION = (
    'if(i=u.config,!(["Visual Studio Code","Visual Studio Code - Insiders",'
    '"Visual Studio Code - Exploration"].includes(nq.env.appName)&&(hH(i,'
    'null!=(r=null==(n=require.main)?void 0:n.paths.map(e=>e+nQ('
    '"f70715b752c50649525efc24a1d133eb")))?r:[])||hH(i,[(0,nV.ej)('
    'nq.env.appRoot,nQ("9e4708daf438152c7e63cf9f3b24d92c"))]))))'
)
PYLANCE_102_GATE_CONDITION = (
    'if(i=u.config,!(["Visual Studio Code","Visual Studio Code - Insiders",'
    '"Visual Studio Code - Exploration"].includes(nK.env.appName)&&(gH(i,'
    'null!=(r=null==(n=require.main)?void 0:n.paths.map(e=>e+n1('
    '"f70715b752c50649525efc24a1d133eb")))?r:[])||gH(i,[(0,nJ.ej)('
    'nK.env.appRoot,n1("9e4708daf438152c7e63cf9f3b24d92c"))]))))'
)


def _pylance_bundle_text(condition: str = PYLANCE_GATE_CONDITION) -> str:
    return f'var before=1;{condition}{{throw new Error("host gate");}}after();'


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
            _write_synthetic_vsix(
                priv_vsix,
                publisher="ms-python",
                name="vscode-pylance",
                extra_files={"dist/extension.bundle.js": _pylance_bundle_text().encode("utf-8")},
            )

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
            self.assertEqual(first["patched"], ["ms-python.vscode-pylance"])
            self.assertTrue((app_ext_dir / "ms-python.vscode-python-envs" / "dist" / "extension.js").exists())
            self.assertTrue((app_ext_dir / "ms-python.vscode-pylance" / "package.json").exists())
            patched_bundle = (
                app_ext_dir / "ms-python.vscode-pylance" / "dist" / "extension.bundle.js"
            ).read_text(encoding="utf-8")
            self.assertIn("if(i=u.config,false){", patched_bundle)
            self.assertNotIn(PYLANCE_GATE_CONDITION, patched_bundle)
            self.assertTrue(patched_bundle.endswith("after();"))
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

    def test_sync_patches_pylance_102_gate_condition(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dist_dir = root / ".extensions" / "dist"
            private_dir = root / ".extensions" / "private"
            app_ext_dir = root / ".vscodium" / "VSCode-win32-x64" / "resources" / "app" / "extensions"
            priv_vsix = private_dir / "ms-python.vscode-pylance-2026.4.102.vsix"
            _write_synthetic_vsix(
                priv_vsix,
                publisher="ms-python",
                name="vscode-pylance",
                version="2026.4.102",
                extra_files={
                    "dist/extension.bundle.js": _pylance_bundle_text(PYLANCE_102_GATE_CONDITION).encode(
                        "utf-8"
                    )
                },
            )
            result = sync_extensions(
                dist_dir=dist_dir,
                private_dir=private_dir,
                app_extensions_dir=app_ext_dir,
                include_private=True,
                dry_run=False,
            )
            self.assertEqual(result["patched"], ["ms-python.vscode-pylance"])
            patched = (
                app_ext_dir / "ms-python.vscode-pylance" / "dist" / "extension.bundle.js"
            ).read_text(encoding="utf-8")
            self.assertIn("if(i=u.config,false){", patched)
            self.assertNotIn(PYLANCE_102_GATE_CONDITION, patched)

    def test_sync_applies_binary_overlays_to_private_extension(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dist_dir = root / ".extensions" / "dist"
            private_dir = root / ".extensions" / "private"
            app_ext_dir = root / ".vscodium" / "VSCode-win32-x64" / "resources" / "app" / "extensions"
            priv_vsix = private_dir / "meta.pyrefly-1.5.9005-win32-x64.vsix"
            _write_synthetic_vsix(
                priv_vsix,
                publisher="meta",
                name="pyrefly",
                version="1.5.9005",
                extra_files={"bin/pyrefly.exe": b"old-binary"},
            )
            fork_binary = root / "fork-python-pyrefly.exe"
            fork_binary.write_bytes(b"new-fork-binary")
            result = sync_extensions(
                dist_dir=dist_dir,
                private_dir=private_dir,
                app_extensions_dir=app_ext_dir,
                include_private=True,
                dry_run=False,
                binary_overlays={
                    "meta.pyrefly": [(fork_binary, "bin/pyrefly.exe")],
                },
            )
            self.assertEqual(result["overlaid"], ["meta.pyrefly"])
            installed_bin = app_ext_dir / "meta.pyrefly" / "bin" / "pyrefly.exe"
            self.assertEqual(installed_bin.read_bytes(), b"new-fork-binary")

    def test_sync_fails_closed_when_pylance_gate_pattern_is_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dist_dir = root / ".extensions" / "dist"
            private_dir = root / ".extensions" / "private"
            app_ext_dir = root / ".vscodium" / "VSCode-win32-x64" / "resources" / "app" / "extensions"
            priv_vsix = private_dir / "ms-python.vscode-pylance-2026.1.0.vsix"
            _write_synthetic_vsix(
                priv_vsix,
                publisher="ms-python",
                name="vscode-pylance",
                extra_files={"dist/extension.bundle.js": b"const noGate = true;"},
            )
            with self.assertRaisesRegex(ValueError, "Pylance host gate"):
                sync_extensions(
                    dist_dir=dist_dir,
                    private_dir=private_dir,
                    app_extensions_dir=app_ext_dir,
                    include_private=True,
                    dry_run=False,
                )

    def test_sync_fails_closed_when_pylance_bundle_is_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dist_dir = root / ".extensions" / "dist"
            private_dir = root / ".extensions" / "private"
            app_ext_dir = root / ".vscodium" / "VSCode-win32-x64" / "resources" / "app" / "extensions"
            priv_vsix = private_dir / "ms-python.vscode-pylance-2026.1.0.vsix"
            _write_synthetic_vsix(priv_vsix, publisher="ms-python", name="vscode-pylance")
            with self.assertRaises(FileNotFoundError):
                sync_extensions(
                    dist_dir=dist_dir,
                    private_dir=private_dir,
                    app_extensions_dir=app_ext_dir,
                    include_private=True,
                    dry_run=False,
                )

    def test_run_shell_step_prepends_tool_paths_once_without_duplicate_keys(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            node_dir = root / "node"
            node_dir.mkdir()
            local_bin = root / "node_modules" / ".bin"
            local_bin.mkdir(parents=True)
            captured: dict[str, object] = {}

            def fake_run(cmd, **kwargs):  # type: ignore[no-untyped-def]
                captured["cmd"] = cmd
                captured["env"] = kwargs.get("env")
                return subprocess.CompletedProcess(cmd, 0)

            old_path = os.environ.get("PATH")
            os.environ["PATH"] = (
                f"SENTINEL{os.pathsep}SENTINEL{os.pathsep}{old_path or ''}"
            )
            try:
                with mock.patch("extensions_cli.subprocess.run", side_effect=fake_run):
                    _run_shell_step("echo ok", cwd=root, node_dir=node_dir)
            finally:
                if old_path is None:
                    os.environ.pop("PATH", None)
                else:
                    os.environ["PATH"] = old_path

            env = captured["env"]
            assert isinstance(env, dict)
            path_keys = [key for key in env if key.lower() == "path"]
            self.assertEqual(path_keys, ["PATH"])
            path_value = str(env["PATH"])
            parts = path_value.split(os.pathsep)
            self.assertEqual(sum(1 for part in parts if part == "SENTINEL"), 1)
            self.assertIn(str(node_dir), parts)
            self.assertIn(str(local_bin), parts)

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

    def test_fingerprint_checkout_detects_missing_and_source_changes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "ext"
            self.assertEqual(fingerprint_checkout(src), "missing")

            src.mkdir()
            (src / "package.json").write_text('{"name":"demo"}', encoding="utf-8")
            (src / "src").mkdir()
            (src / "src" / "index.ts").write_text("export const x = 1;\n", encoding="utf-8")
            # Build artifacts inside node_modules / dist / *.vsix must not affect source fingerprint
            (src / "node_modules" / "pkg").mkdir(parents=True)
            (src / "node_modules" / "pkg" / "a.js").write_text("1", encoding="utf-8")
            (src / "demo.vsix").write_bytes(b"zip")

            first = fingerprint_checkout(src)
            (src / "node_modules" / "pkg" / "a.js").write_text("2", encoding="utf-8")
            (src / "demo.vsix").write_bytes(b"zip2")
            self.assertEqual(fingerprint_checkout(src), first)

            (src / "src" / "index.ts").write_text("export const x = 2;\n", encoding="utf-8")
            self.assertNotEqual(fingerprint_checkout(src), first)

    def test_run_build_skips_unchanged_components_and_rebuilds_only_dirty_one(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            proj = root / "ide-extensions"
            proj.mkdir()
            ext_a = root / ".extensions" / "src" / "ext-a"
            ext_b = root / ".extensions" / "src" / "ext-b"
            for name, ext_dir in [("ext-a", ext_a), ("ext-b", ext_b)]:
                ext_dir.mkdir(parents=True)
                (ext_dir / "node_modules").mkdir()
                (ext_dir / "package.json").write_text(
                    json.dumps({"publisher": "test", "name": name, "version": "1.0.0"}),
                    encoding="utf-8",
                )
                (ext_dir / "src.txt").write_text("v1", encoding="utf-8")

            count_a = (root / "count-a.txt").as_posix()
            count_b = (root / "count-b.txt").as_posix()
            manifest = {
                "tools": [],
                "extensions": [
                    {
                        "id": "test.ext-a",
                        "dir": "ext-a",
                        "buildCommands": [
                            f"python -c \"from pathlib import Path; p=Path('{count_a}'); p.write_text(str(int(p.read_text()) + 1) if p.exists() else '1'); Path('out.vsix').write_bytes(b'a')\""
                        ],
                        "vsixPattern": "*.vsix",
                    },
                    {
                        "id": "test.ext-b",
                        "dir": "ext-b",
                        "buildCommands": [
                            f"python -c \"from pathlib import Path; p=Path('{count_b}'); p.write_text(str(int(p.read_text()) + 1) if p.exists() else '1'); Path('out.vsix').write_bytes(b'b')\""
                        ],
                        "vsixPattern": "*.vsix",
                    },
                ],
            }
            (proj / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

            self.assertEqual(run_build(root, proj, dry_run=False), 0)
            self.assertEqual(Path(count_a).read_text(), "1")
            self.assertEqual(Path(count_b).read_text(), "1")
            self.assertTrue((root / ".extensions" / "dist" / BUILD_STAMPS_FILENAME).is_file())

            fp_after_first = compute_stage_fingerprint("build", repo_root=root, project_root=proj)

            # Second build without edits skips both components
            self.assertEqual(run_build(root, proj, dry_run=False), 0)
            self.assertEqual(Path(count_a).read_text(), "1")
            self.assertEqual(Path(count_b).read_text(), "1")
            self.assertEqual(
                compute_stage_fingerprint("build", repo_root=root, project_root=proj),
                fp_after_first,
            )

            # Editing only ext-a invalidates fingerprint & rebuilds ONLY ext-a
            (ext_a / "src.txt").write_text("v2", encoding="utf-8")
            self.assertNotEqual(
                compute_stage_fingerprint("build", repo_root=root, project_root=proj),
                fp_after_first,
            )
            self.assertEqual(run_build(root, proj, dry_run=False), 0)
            self.assertEqual(Path(count_a).read_text(), "2")
            self.assertEqual(Path(count_b).read_text(), "1")

    def test_sync_fingerprint_invalidates_only_when_vsix_inputs_or_target_change(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            proj = root / "ide-extensions"
            proj.mkdir()
            (proj / "manifest.json").write_text('{"tools":[],"extensions":[]}', encoding="utf-8")
            priv_vsix = root / ".extensions" / "private" / "priv.vsix"
            _write_synthetic_vsix(
                priv_vsix,
                publisher="ms-python",
                name="vscode-pylance",
                version="1.0.0",
                extra_files={"dist/extension.bundle.js": _pylance_bundle_text().encode("utf-8")},
            )

            old_env = os.environ.get("CERBERUS_VSCODIUM_DIR")
            os.environ["CERBERUS_VSCODIUM_DIR"] = str(root / ".vscodium")
            try:
                before = compute_stage_fingerprint("sync", repo_root=root, project_root=proj)
                self.assertFalse(before["installedOk"])
                self.assertEqual(run_sync(root, include_private=True, dry_run=False), 0)
                after = compute_stage_fingerprint("sync", repo_root=root, project_root=proj)
                self.assertTrue(after["installedOk"])
                self.assertEqual(
                    compute_stage_fingerprint("sync", repo_root=root, project_root=proj),
                    after,
                )

                # Updating private VSIX flips sync fingerprint
                _write_synthetic_vsix(
                    priv_vsix,
                    publisher="ms-python",
                    name="vscode-pylance",
                    version="2.0.0",
                    extra_files={"dist/extension.bundle.js": _pylance_bundle_text().encode("utf-8")},
                )
                updated = compute_stage_fingerprint("sync", repo_root=root, project_root=proj)
                self.assertNotEqual(updated["sources"], after["sources"])
            finally:
                if old_env is None:
                    os.environ.pop("CERBERUS_VSCODIUM_DIR", None)
                else:
                    os.environ["CERBERUS_VSCODIUM_DIR"] = old_env


    def test_run_sync_respects_app_dir_override_without_touching_default_app(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            priv_vsix = root / ".extensions" / "private" / "priv.vsix"
            _write_synthetic_vsix(
                priv_vsix,
                publisher="ms-python",
                name="vscode-pylance",
                version="1.0.0",
                extra_files={"dist/extension.bundle.js": _pylance_bundle_text().encode("utf-8")},
            )

            default_app = root / ".vscodium" / "VSCode-win32-x64"
            staged_app = root / ".vscodium" / "VSCode-win32-x64-e46"
            (default_app / "resources" / "app" / "extensions").mkdir(parents=True)
            (staged_app / "resources" / "app" / "extensions").mkdir(parents=True)

            old_env = os.environ.get("CERBERUS_VSCODIUM_DIR")
            os.environ["CERBERUS_VSCODIUM_DIR"] = str(root / ".vscodium")
            try:
                rc = run_sync(root, include_private=True, dry_run=False, app_dir=staged_app)
                self.assertEqual(rc, 0)
                self.assertTrue(
                    (staged_app / "resources" / "app" / "extensions" / "ms-python.vscode-pylance" / "package.json").is_file()
                )
                self.assertFalse(
                    (default_app / "resources" / "app" / "extensions" / "ms-python.vscode-pylance").exists()
                )
            finally:
                if old_env is None:
                    os.environ.pop("CERBERUS_VSCODIUM_DIR", None)
                else:
                    os.environ["CERBERUS_VSCODIUM_DIR"] = old_env


if __name__ == "__main__":
    unittest.main()
