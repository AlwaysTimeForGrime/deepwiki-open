"""Unit tests for rebrand_cerberus transforms, asset overlay sync, and clean git reset."""

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from rebrand_cerberus import (
    apply_rebrand,
    clear_extension_control_url,
    rebrand_build_cli_sh,
    rebrand_dev_build,
    rebrand_dev_build_sh,
    rebrand_linux_appdata,
    rebrand_linux_desktop,
    rebrand_prepare_vscode,
    rebrand_utils_sh,
    rebrand_visual_elements_manifest,
    reset_vscode_checkout,
)

SAMPLE_PREPARE_VSCODE = """#!/usr/bin/env bash
if [[ "${VSCODE_QUALITY}" == "insider" ]]; then
  cp -rp src/insider/* vscode/
else
  cp -rp src/stable/* vscode/
fi

cd vscode || exit 1

setpath "product" "licenseUrl" "https://github.com/VSCodium/vscodium/blob/master/LICENSE"
setpath "product" "reportIssueUrl" "https://github.com/VSCodium/vscodium/issues/new"
setpath_json "product" "extensionsGallery" '{"serviceUrl": "https://open-vsx.org/vscode/gallery", "itemUrl": "https://open-vsx.org/vscode/item", "controlUrl": "https://raw.githubusercontent.com/EclipseFdn/publish-extensions/refs/heads/master/extension-control/extensions.json"}'

if [[ "${DISABLE_UPDATE}" != "yes" ]]; then
  setpath "product" "updateUrl" "https://raw.githubusercontent.com/VSCodium/versions/refs/heads/master"
  setpath "product" "downloadUrl" "https://github.com/VSCodium/vscodium/releases"
fi

if [[ "${VSCODE_QUALITY}" == "insider" ]]; then
  setpath "product" "nameShort" "VSCodium - Insiders"
  setpath "product" "applicationName" "codium-insiders"
else
  setpath "product" "nameShort" "VSCodium"
  setpath "product" "nameLong" "VSCodium"
  setpath "product" "applicationName" "codium"
  setpath "product" "linuxIconName" "vscodium"
  setpath "product" "quality" "stable"
  setpath "product" "urlProtocol" "vscodium"
  setpath "product" "serverApplicationName" "codium-server"
  setpath "product" "serverDataFolderName" ".vscodium-server"
  setpath "product" "darwinBundleIdentifier" "com.vscodium"
  setpath "product" "win32AppUserModelId" "VSCodium.VSCodium"
  setpath "product" "win32DirName" "VSCodium"
  setpath "product" "win32MutexName" "vscodium"
  setpath "product" "win32NameVersion" "VSCodium"
  setpath "product" "win32RegValueName" "VSCodium"
  setpath "product" "win32ShellNameShort" "VSCodium"
  setpath "product" "win32AppId" "{{763CBF88-25C6-4B10-952F-326AE657F16B}"
  setpath "product" "win32x64AppId" "{{88DA3577-054F-4CA1-8122-7D820494CFFB}"
  setpath "product" "win32arm64AppId" "{{67DEE444-3D04-4258-B92A-BC1F0FF2CAE4}"
  setpath "product" "win32UserAppId" "{{0FD05EB4-651E-4E78-A062-515204B47A3A}"
  setpath "product" "win32x64UserAppId" "{{2E1F05D1-C245-4562-81EE-28188DB6FD17}"
  setpath "product" "win32arm64UserAppId" "{{57FD70A5-1B8D-4875-9F40-C5553F094828}"
  setpath "product" "tunnelApplicationName" "codium-tunnel"
  setpath "product" "win32TunnelServiceMutex" "vscodium-tunnelservice"
  setpath "product" "win32TunnelMutex" "vscodium-tunnel"
  setpath "product" "win32ContextMenu.x64.clsid" "D910D5E6-B277-4F4A-BDC5-759A34EEE25D"
  setpath "product" "win32ContextMenu.arm64.clsid" "4852FC55-4A84-4EA1-9C86-D53BE3DF83C0"
fi

replace 's|Microsoft Corporation|VSCodium|' package.json
setpath "resources/server/manifest" "name" "VSCodium"
setpath "resources/server/manifest" "short_name" "VSCodium"
replace 's|Microsoft Corporation|VSCodium|' build/lib/electron.ts
replace 's|([0-9]) Microsoft|\\1 VSCodium|' build/lib/electron.ts
sed -i "s/code-oss/codium/" resources/linux/debian/postinst.template
sed -i 's|https://code.visualstudio.com|https://vscodium.com|' build/win32/code.iss
sed -i 's|Microsoft Corporation|VSCodium|' build/win32/code.iss
"""

SAMPLE_DEV_BUILD_SH = """#!/usr/bin/env bash
export APP_NAME="VSCodium"
export ASSETS_REPOSITORY="VSCodium/vscodium"
export BINARY_NAME="codium"
export CI_BUILD="no"
export GH_REPO_PATH="VSCodium/vscodium"
export ORG_NAME="VSCodium"

if [[ "${SKIP_SOURCE}" == "no" ]]; then
  rm -rf vscode* VSCode*
else
  if [[ "${SKIP_ASSETS}" != "no" ]]; then
    rm -rf vscode-* VSCode-*
  fi
fi
"""

SAMPLE_PREPARE_VSCODE_INSTALL = """#!/usr/bin/env bash
cd vscode || exit 1

# {{{ install dependencies
export ELECTRON_SKIP_BINARY_DOWNLOAD=1
export PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1

node build/npm/preinstall.ts

for i in {1..5}; do # try 5 times
  if [[ "${CI_BUILD}" != "no" && "${OS_NAME}" == "osx" ]]; then
    CXX=clang++ npm ci && break
  else
    npm ci && break
  fi

  if [[ $i == 5 ]]; then
    echo "Npm install failed too many times" >&2
    exit 1
  fi
  echo "Npm install failed $i, trying again..."

  sleep $(( 15 * (i + 1)))
done
# }}}

cd ..
"""

SAMPLE_UTILS_SH = """#!/usr/bin/env bash
APP_NAME="${APP_NAME:-VSCodium}"
APP_NAME_LC="$( echo "${APP_NAME}" | awk '{print tolower($0)}' )"
BINARY_NAME="${BINARY_NAME:-codium}"
ORG_NAME="${ORG_NAME:-VSCodium}"
"""

SAMPLE_BUILD_CLI_SH = """#!/usr/bin/env bash
export VSCODE_CLI_UPDATE_ENDPOINT="https://raw.githubusercontent.com/VSCodium/versions/refs/heads/master"

if [[ "${VSCODE_QUALITY}" == "insider" ]]; then
  export VSCODE_CLI_DOWNLOAD_ENDPOINT="https://github.com/VSCodium/vscodium-insiders/releases"
else
  export VSCODE_CLI_DOWNLOAD_ENDPOINT="https://github.com/VSCodium/vscodium/releases"
fi
"""

SAMPLE_VISUAL_ELEMENTS = """<Application xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
\t<VisualElements
\t\tBackgroundColor="#2D2D30"
\t\tShowNameOnSquare150x150Logo="on"
\t\tSquare150x150Logo="resources\\app\\resources\\win32\\code_150x150.png"
\t\tSquare70x70Logo="resources\\app\\resources\\win32\\code_70x70.png"
\t\tForegroundText="light"
\t\tShortDisplayName="VSCodium" />
</Application>"""


class RebrandTransformsTest(unittest.TestCase):
    def test_rebrand_prepare_vscode_is_complete_and_idempotent(self) -> None:
        once = rebrand_prepare_vscode(SAMPLE_PREPARE_VSCODE)
        twice = rebrand_prepare_vscode(once)
        self.assertEqual(once, twice)

        self.assertIn('setpath "product" "nameShort" "Cerberus"', once)
        self.assertIn('setpath "product" "nameLong" "Cerberus"', once)
        self.assertIn('setpath "product" "applicationName" "cerberus"', once)
        self.assertIn('setpath "product" "dataFolderName" ".cerberus"', once)
        self.assertIn('setpath "product" "linuxIconName" "cerberus"', once)
        self.assertIn('setpath "product" "urlProtocol" "cerberus"', once)
        self.assertIn('setpath "product" "serverApplicationName" "cerberus-server"', once)
        self.assertIn('setpath "product" "serverDataFolderName" ".cerberus-server"', once)
        self.assertIn('setpath "product" "darwinBundleIdentifier" "com.cerberus.ide"', once)
        self.assertIn('setpath "product" "win32AppUserModelId" "Cerberus.Cerberus"', once)
        self.assertIn('setpath "product" "win32DirName" "Cerberus"', once)
        self.assertIn('setpath "product" "win32MutexName" "cerberus"', once)
        self.assertIn('setpath "product" "win32NameVersion" "Cerberus"', once)
        self.assertIn('setpath "product" "win32RegValueName" "Cerberus"', once)
        self.assertIn('setpath "product" "win32ShellNameShort" "Cerberus"', once)
        self.assertIn('setpath "product" "tunnelApplicationName" "cerberus-tunnel"', once)
        self.assertIn('setpath "product" "win32TunnelServiceMutex" "cerberus-tunnelservice"', once)
        self.assertIn('setpath "product" "win32TunnelMutex" "cerberus-tunnel"', once)

        # Stable Windows App/CLSID GUIDs must not match upstream VSCodium GUIDs
        self.assertNotIn("763CBF88-25C6-4B10-952F-326AE657F16B", once)
        self.assertNotIn("D910D5E6-B277-4F4A-BDC5-759A34EEE25D", once)

        # Ensure cp -rp src/stable/* block at top does not receive setpath calls
        top_section = once.split("cd vscode", 1)[0]
        self.assertNotIn('setpath "product"', top_section)

        # Stable branch replacements in package, electron.ts, manifest, and code.iss
        self.assertIn("replace 's|Microsoft Corporation|Cerberus|' package.json", once)
        self.assertIn("replace 's|Microsoft Corporation|Cerberus|' build/lib/electron.ts", once)
        self.assertIn("replace 's|([0-9]) Microsoft|\\1 Cerberus|' build/lib/electron.ts", once)
        self.assertIn('setpath "resources/server/manifest" "name" "Cerberus"', once)
        self.assertIn('setpath "resources/server/manifest" "short_name" "Cerberus"', once)
        self.assertIn("sed -i \"s/code-oss/cerberus/\" resources/linux/debian/postinst.template", once)
        self.assertIn("sed -i 's|Microsoft Corporation|Cerberus|' build/win32/code.iss", once)
        self.assertNotIn("VSCodium/vscodium", once)
        self.assertNotIn("EclipseFdn/publish-extensions", once)
        self.assertIn('"controlUrl": ""', once)

    def test_clear_extension_control_url_preserves_gallery_and_is_idempotent(self) -> None:
        raw = json.dumps(
            {
                "nameShort": "Cerberus",
                "extensionsGallery": {
                    "serviceUrl": "https://open-vsx.org/vscode/gallery",
                    "controlUrl": "https://raw.githubusercontent.com/EclipseFdn/publish-extensions/refs/heads/master/extension-control/extensions.json",
                },
            },
            indent=2,
        ) + "\n"
        cleared = clear_extension_control_url(raw)
        data = json.loads(cleared)
        self.assertEqual(data["extensionsGallery"]["serviceUrl"], "https://open-vsx.org/vscode/gallery")
        self.assertEqual(data["extensionsGallery"]["controlUrl"], "")
        self.assertEqual(clear_extension_control_url(cleared), cleared)

    def test_shell_scripts_and_manifests_rebrand_idempotently(self) -> None:
        dev_once = rebrand_dev_build_sh(SAMPLE_DEV_BUILD_SH)
        self.assertEqual(dev_once, rebrand_dev_build_sh(dev_once))
        self.assertIn('export APP_NAME="Cerberus"', dev_once)
        self.assertIn('export BINARY_NAME="cerberus"', dev_once)
        self.assertIn('export ORG_NAME="Cerberus"', dev_once)
        self.assertIn('export DISABLE_UPDATE="yes"', dev_once)

        utils_once = rebrand_utils_sh(SAMPLE_UTILS_SH)
        self.assertEqual(utils_once, rebrand_utils_sh(utils_once))
        self.assertIn('APP_NAME="${APP_NAME:-Cerberus}"', utils_once)
        self.assertIn('BINARY_NAME="${BINARY_NAME:-cerberus}"', utils_once)
        self.assertIn('ORG_NAME="${ORG_NAME:-Cerberus}"', utils_once)

        cli_once = rebrand_build_cli_sh(SAMPLE_BUILD_CLI_SH)
        self.assertEqual(cli_once, rebrand_build_cli_sh(cli_once))
        self.assertIn('export VSCODE_CLI_UPDATE_ENDPOINT=""', cli_once)
        self.assertIn('export VSCODE_CLI_DOWNLOAD_ENDPOINT=""', cli_once)

        manifest_once = rebrand_visual_elements_manifest(SAMPLE_VISUAL_ELEMENTS)
        self.assertEqual(manifest_once, rebrand_visual_elements_manifest(manifest_once))
        self.assertIn('BackgroundColor="#141416"', manifest_once)
        self.assertIn('ShortDisplayName="Cerberus"', manifest_once)

        desktop = rebrand_linux_desktop("Keywords=vscodium;codium;vscode;\n")
        self.assertEqual(desktop, "Keywords=cerberus;vscode;\n")

        appdata = rebrand_linux_appdata(
            "<name>VSCodium</name>\n<url>https://vscodium.com</url>\n"
        )
        self.assertIn("<name>Cerberus</name>", appdata)
        self.assertIn("https://cerberus.local", appdata)

    def test_rebrand_dev_build_scopes_cleanup_and_is_idempotent(self) -> None:
        once = rebrand_dev_build(SAMPLE_DEV_BUILD_SH)
        twice = rebrand_dev_build(once)
        self.assertEqual(once, twice)
        self.assertNotIn("rm -rf vscode-* VSCode-*", once)
        self.assertNotIn("rm -rf vscode* VSCode*", once)
        self.assertNotIn("VSCode-*", once)
        self.assertNotIn("VSCode*", once)
        self.assertIn(
            'rm -rf "vscode-${VSCODE_QUALITY}" "vscode-${VSCODE_QUALITY}-min" vscode-insiders*',
            once,
        )
        self.assertIn(
            'rm -rf vscode "vscode-${VSCODE_QUALITY}" "vscode-${VSCODE_QUALITY}-min" vscode-insiders*',
            once,
        )

    def test_rebrand_prepare_vscode_injects_spectre_props_and_node_pty_postinstall_idempotently(self) -> None:
        once = rebrand_prepare_vscode(SAMPLE_PREPARE_VSCODE_INSTALL)
        twice = rebrand_prepare_vscode(once)
        self.assertEqual(once, twice)

        self.assertIn("ForceImportBeforeCppProps", once)
        self.assertIn("build/windows/no_spectre.props", once)
        self.assertIn("node_modules/node-pty/scripts/post-install.js", once)

        props_idx = once.index("ForceImportBeforeCppProps")
        preinstall_idx = once.index("node build/npm/preinstall.ts")
        done_idx = once.index("\ndone")
        postinstall_idx = once.index("node_modules/node-pty/scripts/post-install.js")
        self.assertLess(props_idx, preinstall_idx)
        self.assertLess(done_idx, postinstall_idx)

    def test_apply_rebrand_respects_dry_run_and_syncs_brand_tree(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            vsc_dir = root / "vscodium"
            brand_dir = root / "brand"
            (vsc_dir / "dev").mkdir(parents=True)
            (vsc_dir / "src" / "stable" / "resources" / "win32").mkdir(parents=True)
            (vsc_dir / "src" / "stable" / "resources" / "linux").mkdir(parents=True)
            (brand_dir / "resources" / "win32").mkdir(parents=True)
            patches_dir = root / "patches" / "user"
            patches_dir.mkdir(parents=True)
            (patches_dir / "01-demo.patch").write_text("diff --git a/a b/a\n", encoding="utf-8")
            (root / "no_spectre.props").write_text("<Project/>\n", encoding="utf-8")

            # Create both default app dir and custom staged app dir with controlUrl set
            default_product = vsc_dir / "VSCode-win32-x64" / "resources" / "app" / "product.json"
            staged_app_dir = root / "VSCode-win32-x64-e46"
            staged_product = staged_app_dir / "resources" / "app" / "product.json"
            product_payload = json.dumps(
                {
                    "nameShort": "Cerberus",
                    "extensionsGallery": {
                        "serviceUrl": "https://open-vsx.org/vscode/gallery",
                        "controlUrl": "https://example.invalid/control.json",
                    },
                },
                indent=2,
            ) + "\n"
            for p in (default_product, staged_product):
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(product_payload, encoding="utf-8")

            (vsc_dir / "prepare_vscode.sh").write_text(SAMPLE_PREPARE_VSCODE, encoding="utf-8")
            (vsc_dir / "dev" / "build.sh").write_text(SAMPLE_DEV_BUILD_SH, encoding="utf-8")
            (vsc_dir / "utils.sh").write_text(SAMPLE_UTILS_SH, encoding="utf-8")
            (vsc_dir / "build_cli.sh").write_text(SAMPLE_BUILD_CLI_SH, encoding="utf-8")
            (vsc_dir / "announcements-extra.json").write_text('[{"id":"#1"}]', encoding="utf-8")
            (vsc_dir / "src" / "stable" / "resources" / "win32" / "VisualElementsManifest.xml").write_text(
                SAMPLE_VISUAL_ELEMENTS, encoding="utf-8"
            )
            (vsc_dir / "src" / "stable" / "resources" / "linux" / "code.desktop").write_text(
                "Keywords=vscodium;codium;vscode;\n", encoding="utf-8"
            )
            (brand_dir / "resources" / "win32" / "code.ico").write_bytes(b"ICONDATA")

            apply_rebrand(vsc_dir, brand_dir, dry_run=True)
            self.assertFalse(
                (vsc_dir / "src" / "stable" / "resources" / "win32" / "code.ico").exists()
            )
            self.assertFalse(
                (vsc_dir / "build" / "windows" / "no_spectre.props").exists()
            )
            self.assertEqual(
                (vsc_dir / "dev" / "build.sh").read_text(encoding="utf-8"),
                SAMPLE_DEV_BUILD_SH,
            )

            report = apply_rebrand(vsc_dir, brand_dir, dry_run=False, app_dir=staged_app_dir)
            self.assertGreaterEqual(report["copied_assets"], 3)
            self.assertEqual(
                (vsc_dir / "src" / "stable" / "resources" / "win32" / "code.ico").read_bytes(),
                b"ICONDATA",
            )
            self.assertEqual(
                (vsc_dir / "patches" / "user" / "01-demo.patch").read_text(encoding="utf-8"),
                "diff --git a/a b/a\n",
            )
            self.assertEqual(
                (vsc_dir / "build" / "windows" / "no_spectre.props").read_text(encoding="utf-8"),
                "<Project/>\n",
            )
            self.assertEqual(
                (vsc_dir / "announcements-extra.json").read_text(encoding="utf-8").strip(),
                "[]",
            )
            dev_build_text = (vsc_dir / "dev" / "build.sh").read_text(encoding="utf-8")
            self.assertIn('export APP_NAME="Cerberus"', dev_build_text)
            self.assertNotIn("rm -rf vscode-* VSCode-*", dev_build_text)
            self.assertNotIn("rm -rf vscode* VSCode*", dev_build_text)
            self.assertIn(
                'rm -rf "vscode-${VSCODE_QUALITY}" "vscode-${VSCODE_QUALITY}-min" vscode-insiders*',
                dev_build_text,
            )
            self.assertNotIn(
                b"\r\n",
                (vsc_dir / "dev" / "build.sh").read_bytes(),
            )
            # Only staged app product.json cleared; default app untouched when app_dir specified
            self.assertEqual(
                json.loads(staged_product.read_text(encoding="utf-8"))["extensionsGallery"]["controlUrl"],
                "",
            )
            self.assertEqual(
                json.loads(default_product.read_text(encoding="utf-8"))["extensionsGallery"]["controlUrl"],
                "https://example.invalid/control.json",
            )

    def test_reset_vscode_checkout_preserves_node_modules(self) -> None:
        if not shutil.which("git"):
            self.skipTest("git not available")
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "vscode"
            repo.mkdir()
            subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True)
            subprocess.run(["git", "config", "user.email", "t@local"], cwd=repo, check=True)
            (repo / ".gitignore").write_text("node_modules/\n", encoding="utf-8")
            (repo / "tracked.txt").write_text("clean\n", encoding="utf-8")
            subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
            subprocess.run(["git", "commit", "-q", "-m", "base"], cwd=repo, check=True)

            (repo / "tracked.txt").write_text("patched-vscodium\n", encoding="utf-8")
            (repo / "untracked-patch.txt").write_text("temp\n", encoding="utf-8")
            nm = repo / "node_modules" / "pkg"
            nm.mkdir(parents=True)
            (nm / "index.js").write_text("kept\n", encoding="utf-8")

            changed = reset_vscode_checkout(repo)
            self.assertTrue(changed)
            self.assertEqual((repo / "tracked.txt").read_text(encoding="utf-8"), "clean\n")
            self.assertFalse((repo / "untracked-patch.txt").exists())
            self.assertTrue((nm / "index.js").exists())
            self.assertFalse(reset_vscode_checkout(repo))


if __name__ == "__main__":
    unittest.main()
