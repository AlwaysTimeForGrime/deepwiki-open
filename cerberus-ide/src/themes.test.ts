import * as fs from "node:fs";
import * as path from "node:path";
import { describe, expect, it } from "vitest";
import {
  buildIconManifest,
  buildSvgCatalog,
} from "../scripts/generateUboatIcons.mjs";

const IDE_ROOT = path.resolve(import.meta.dirname, "..");
const THEME_DIR = path.join(IDE_ROOT, "themes", "uboat");
const ICONS_DIR = path.join(THEME_DIR, "icons");

interface IconThemeManifest {
  file: string;
  folder: string;
  folderExpanded: string;
  rootFolder: string;
  rootFolderExpanded: string;
  iconDefinitions: Record<string, { iconPath: string }>;
  fileExtensions: Record<string, string>;
  fileNames: Record<string, string>;
  folderNames: Record<string, string>;
  folderNamesExpanded: Record<string, string>;
}

function readJson<T>(filePath: string): T {
  return JSON.parse(fs.readFileSync(filePath, "utf-8")) as T;
}

interface ColorThemeManifest {
  name: string;
  type: "dark" | "light";
  semanticHighlighting: boolean;
  colors: Record<string, string>;
  tokenColors: Array<{
    name?: string;
    scope?: string | string[];
    settings: { foreground?: string; fontStyle?: string };
  }>;
  semanticTokenColors: Record<
    string,
    string | { foreground?: string; fontStyle?: string }
  >;
}

const HEX_COLOR_RE = /^#[0-9a-fA-F]{6}([0-9a-fA-F]{2})?$/;

function hexToLinearRgb(hex: string): [number, number, number] {
  const clean = hex.slice(1, 7);
  const channels = [0, 2, 4].map((idx) => {
    const srgb = Number.parseInt(clean.slice(idx, idx + 2), 16) / 255;
    return srgb <= 0.03928 ? srgb / 12.92 : ((srgb + 0.055) / 1.055) ** 2.4;
  });
  return [channels[0]!, channels[1]!, channels[2]!];
}

function relativeLuminance(hex: string): number {
  const [r, g, b] = hexToLinearRgb(hex);
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

function contrastRatio(fgHex: string, bgHex: string): number {
  const l1 = relativeLuminance(fgHex);
  const l2 = relativeLuminance(bgHex);
  const lighter = Math.max(l1, l2);
  const darker = Math.min(l1, l2);
  return (lighter + 0.05) / (darker + 0.05);
}

const REQUIRED_WORKBENCH_KEYS = [
  "editor.background",
  "editor.foreground",
  "sideBar.background",
  "sideBar.foreground",
  "activityBar.background",
  "activityBar.foreground",
  "activityBarBadge.background",
  "statusBar.background",
  "statusBar.foreground",
  "titleBar.activeBackground",
  "panel.background",
  "tab.activeBackground",
  "tab.activeBorderTop",
  "focusBorder",
  "terminal.background",
  "terminal.foreground",
] as const;

describe("Cerberus U-Boat icon theme", () => {
  it("defines valid transparent 16x16 SVGs with zero missing or orphaned files", () => {
    const iconManifestPath = path.join(THEME_DIR, "uboat-icon-theme.json");
    expect(fs.existsSync(iconManifestPath)).toBe(true);
    const manifest = readJson<IconThemeManifest>(iconManifestPath);

    expect(manifest.file).toBeTruthy();
    expect(manifest.folder).toBeTruthy();
    expect(manifest.folderExpanded).toBeTruthy();
    expect(manifest.rootFolder).toBeTruthy();
    expect(manifest.rootFolderExpanded).toBeTruthy();
    expect(manifest.iconDefinitions[manifest.file]).toBeDefined();
    expect(manifest.iconDefinitions[manifest.folder]).toBeDefined();
    expect(manifest.iconDefinitions[manifest.folderExpanded]).toBeDefined();
    expect(manifest.iconDefinitions[manifest.rootFolder]).toBeDefined();
    expect(manifest.iconDefinitions[manifest.rootFolderExpanded]).toBeDefined();

    const referencedSvgs = new Set<string>();
    for (const [defId, def] of Object.entries(manifest.iconDefinitions)) {
      const resolved = path.resolve(THEME_DIR, def.iconPath);
      expect(
        fs.existsSync(resolved),
        `missing SVG for ${defId}: ${def.iconPath}`,
      ).toBe(true);
      expect(resolved.endsWith(".svg")).toBe(true);

      const svg = fs.readFileSync(resolved, "utf-8");
      expect(svg.trimStart().startsWith("<svg")).toBe(true);
      expect(svg).toContain('viewBox="0 0 16 16"');
      expect(svg).not.toMatch(
        /<rect[^>]*(?:width="(?:16|100%)"[^>]*height="(?:16|100%)"|height="(?:16|100%)"[^>]*width="(?:16|100%)")/i,
      );
      expect(svg).not.toMatch(/d="M0[\s,]+0[HVhv0-9\s,]*16/);
      expect(svg).toMatch(/fill="#(?:1c2a30|152127|2d3940)"/i);
      referencedSvgs.add(resolved);
    }

    const diskFiles = fs.readdirSync(ICONS_DIR);
    for (const name of diskFiles) {
      expect(name.endsWith(".svg"), `unexpected non-SVG file: ${name}`).toBe(
        true,
      );
    }
    const diskSvgs = diskFiles
      .filter((name) => name.endsWith(".svg"))
      .map((name) => path.resolve(ICONS_DIR, name));
    expect(diskSvgs.length).toBeGreaterThan(0);
    for (const onDisk of diskSvgs) {
      expect(
        referencedSvgs.has(onDisk),
        `orphaned SVG in icons/: ${path.basename(onDisk)}`,
      ).toBe(true);
    }

    const expectedDefs = new Set(Object.keys(manifest.iconDefinitions));
    const usedDefs = new Set<string>([
      manifest.file,
      manifest.folder,
      manifest.folderExpanded,
      manifest.rootFolder,
      manifest.rootFolderExpanded,
    ]);
    for (const mapping of [
      manifest.fileExtensions,
      manifest.fileNames,
      manifest.folderNames,
      manifest.folderNamesExpanded,
    ]) {
      for (const target of Object.values(mapping)) {
        expect(expectedDefs.has(target), `unknown icon ref: ${target}`).toBe(
          true,
        );
        usedDefs.add(target);
      }
    }
    for (const defId of expectedDefs) {
      expect(usedDefs.has(defId), `unused iconDefinition: ${defId}`).toBe(true);
    }
  });

  it("keeps generated SVGs and uboat-icon-theme.json in byte-for-byte sync with disk", () => {
    const expectedCatalog = buildSvgCatalog();
    const expectedNames = Object.keys(expectedCatalog).sort();
    const diskNames = fs.readdirSync(ICONS_DIR).sort();
    expect(diskNames).toEqual(expectedNames);

    for (const name of expectedNames) {
      expect(fs.readFileSync(path.join(ICONS_DIR, name), "utf-8")).toBe(
        expectedCatalog[name],
      );
    }

    const expectedManifest = `${JSON.stringify(buildIconManifest(expectedNames), null, 2)}\n`;
    expect(
      fs.readFileSync(path.join(THEME_DIR, "uboat-icon-theme.json"), "utf-8"),
    ).toBe(expectedManifest);
  });

  it("maps Cerberus monorepo folders, file names, and extensions", () => {
    const manifest = readJson<IconThemeManifest>(
      path.join(THEME_DIR, "uboat-icon-theme.json"),
    );

    for (const folder of [
      "reflex",
      "bench",
      "guardian",
      "inference",
      "cerberus-ide",
      "reflex-web",
      "codium-shell",
      "ide-extensions",
      "src",
      "tests",
      "docs",
    ]) {
      expect(
        manifest.folderNames[folder],
        `folderNames[${folder}]`,
      ).toBeTruthy();
      expect(
        manifest.folderNamesExpanded[folder],
        `folderNamesExpanded[${folder}]`,
      ).toBeTruthy();
    }

    for (const fileName of [
      "moon.yml",
      "AGENTS.md",
      "uv.lock",
      "pyproject.toml",
      ".gitignore",
      "package.json",
      "Cargo.toml",
    ]) {
      expect(
        manifest.fileNames[fileName],
        `fileNames[${fileName}]`,
      ).toBeTruthy();
    }

    for (const ext of [
      "py",
      "ts",
      "tsx",
      "rs",
      "rl",
      "scip",
      "cypher",
      "myst.md",
    ]) {
      expect(
        manifest.fileExtensions[ext],
        `fileExtensions[${ext}]`,
      ).toBeTruthy();
    }
  });
});

describe("Cerberus U-Boat color themes", () => {
  const expectedThemes: Array<{
    file: string;
    name: string;
    type: "dark" | "light";
    anchors: { editorBg: string; sideBarBg: string; cursorFg: string };
  }> = [
    {
      file: "uboat-dark-color-theme.json",
      name: "Cerberus U-Boat Dark",
      type: "dark",
      anchors: {
        editorBg: "#0d161b",
        sideBarBg: "#121b20",
        cursorFg: "#d14d41",
      },
    },
    {
      file: "uboat-light-color-theme.json",
      name: "Cerberus U-Boat Light",
      type: "light",
      anchors: {
        editorBg: "#f5f0e8",
        sideBarBg: "#ebe4da",
        cursorFg: "#a83228",
      },
    },
  ];

  for (const spec of expectedThemes) {
    it(`defines ${spec.name} with valid hex colors, tokens, and AAA editor contrast`, () => {
      const themePath = path.join(THEME_DIR, spec.file);
      expect(
        fs.existsSync(themePath),
        `missing color theme: ${spec.file}`,
      ).toBe(true);
      const theme = readJson<ColorThemeManifest>(themePath);

      expect(theme.name).toBe(spec.name);
      expect(theme.type).toBe(spec.type);
      expect(theme.semanticHighlighting).toBe(true);
      expect(theme.colors["editor.background"]).toBe(spec.anchors.editorBg);
      expect(theme.colors["sideBar.background"]).toBe(spec.anchors.sideBarBg);
      expect(theme.colors["editorCursor.foreground"]).toBe(
        spec.anchors.cursorFg,
      );

      for (const key of REQUIRED_WORKBENCH_KEYS) {
        expect(theme.colors[key], `${spec.file} colors[${key}]`).toBeTruthy();
      }

      for (const [key, val] of Object.entries(theme.colors)) {
        expect(
          HEX_COLOR_RE.test(val),
          `${spec.file} invalid hex in colors[${key}]: ${val}`,
        ).toBe(true);
      }

      expect(theme.tokenColors.length).toBeGreaterThan(10);
      for (const rule of theme.tokenColors) {
        const scopes = Array.isArray(rule.scope)
          ? rule.scope
          : rule.scope
            ? [rule.scope]
            : [];
        expect(
          scopes.length,
          `${spec.file} tokenColor missing scope (${rule.name ?? "unnamed"})`,
        ).toBeGreaterThan(0);
        if (rule.settings.foreground !== undefined) {
          expect(
            HEX_COLOR_RE.test(rule.settings.foreground),
            `${spec.file} invalid tokenColor hex: ${rule.settings.foreground}`,
          ).toBe(true);
        }
      }

      expect(Object.keys(theme.semanticTokenColors).length).toBeGreaterThan(5);
      for (const [tokenKey, tokenVal] of Object.entries(
        theme.semanticTokenColors,
      )) {
        const fg =
          typeof tokenVal === "string" ? tokenVal : tokenVal.foreground;
        if (fg !== undefined) {
          expect(
            HEX_COLOR_RE.test(fg),
            `${spec.file} invalid semanticTokenColors[${tokenKey}]: ${fg}`,
          ).toBe(true);
        }
      }

      const editorFg = theme.colors["editor.foreground"]!;
      const editorBg = theme.colors["editor.background"]!;
      const ratio = contrastRatio(editorFg, editorBg);
      expect(
        ratio,
        `${spec.file} editor contrast ratio ${ratio.toFixed(2)} < 7.0`,
      ).toBeGreaterThanOrEqual(7.0);

      const aaTextPairs: Array<[string, string, string]> = [
        [
          "button",
          theme.colors["button.foreground"]!,
          theme.colors["button.background"]!,
        ],
        [
          "badge",
          theme.colors["badge.foreground"]!,
          theme.colors["badge.background"]!,
        ],
        [
          "activityBarBadge",
          theme.colors["activityBarBadge.foreground"]!,
          theme.colors["activityBarBadge.background"]!,
        ],
        [
          "statusBar",
          theme.colors["statusBar.foreground"]!,
          theme.colors["statusBar.background"]!,
        ],
        [
          "sideBar",
          theme.colors["sideBar.foreground"]!,
          theme.colors["sideBar.background"]!,
        ],
        [
          "activityBar.inactive",
          theme.colors["activityBar.inactiveForeground"]!,
          theme.colors["activityBar.background"]!,
        ],
        [
          "tab.inactive",
          theme.colors["tab.inactiveForeground"]!,
          theme.colors["tab.inactiveBackground"]!,
        ],
        [
          "input.placeholder",
          theme.colors["input.placeholderForeground"]!,
          theme.colors["input.background"]!,
        ],
        [
          "list.error",
          theme.colors["list.errorForeground"]!,
          theme.colors["sideBar.background"]!,
        ],
        [
          "panelTitle.inactive",
          theme.colors["panelTitle.inactiveForeground"]!,
          theme.colors["panel.background"]!,
        ],
        [
          "gitDecoration.deleted",
          theme.colors["gitDecoration.deletedResourceForeground"]!,
          theme.colors["sideBar.background"]!,
        ],
      ];
      for (const [label, fg, bg] of aaTextPairs) {
        const pairRatio = contrastRatio(fg, bg);
        expect(
          pairRatio,
          `${spec.file} ${label} contrast ${pairRatio.toFixed(2)} < 4.5 (${fg} on ${bg})`,
        ).toBeGreaterThanOrEqual(4.5);
      }

      for (const semanticKey of ["keyword", "comment", "function", "string"]) {
        const entry = theme.semanticTokenColors[semanticKey]!;
        const fg = typeof entry === "string" ? entry : entry.foreground!;
        const semRatio = contrastRatio(fg, editorBg);
        expect(
          semRatio,
          `${spec.file} semantic ${semanticKey} contrast ${semRatio.toFixed(2)} < 4.5`,
        ).toBeGreaterThanOrEqual(4.5);
      }
    });
  }
});

interface PackageJsonThemes {
  categories: string[];
  contributes: {
    themes?: Array<{ label: string; uiTheme: string; path: string }>;
    iconThemes?: Array<{ id: string; label: string; path: string }>;
    configurationDefaults?: Record<string, unknown>;
  };
}

describe("cerberus-ide theme registration and defaults", () => {
  it("contributes Dark/Light color themes, U-Boat icon theme, and configurationDefaults", () => {
    const pkg = readJson<PackageJsonThemes>(
      path.join(IDE_ROOT, "package.json"),
    );

    expect(pkg.categories).toContain("Themes");
    expect(pkg.contributes.themes).toEqual(
      expect.arrayContaining([
        {
          label: "Cerberus U-Boat Dark",
          uiTheme: "vs-dark",
          path: "./themes/uboat/uboat-dark-color-theme.json",
        },
        {
          label: "Cerberus U-Boat Light",
          uiTheme: "vs",
          path: "./themes/uboat/uboat-light-color-theme.json",
        },
      ]),
    );
    expect(pkg.contributes.iconThemes).toEqual(
      expect.arrayContaining([
        {
          id: "cerberus-uboat",
          label: "Cerberus U-Boat Icons",
          path: "./themes/uboat/uboat-icon-theme.json",
        },
      ]),
    );
    expect(pkg.contributes.configurationDefaults).toMatchObject({
      "workbench.colorTheme": "Cerberus U-Boat Dark",
      "workbench.preferredDarkColorTheme": "Cerberus U-Boat Dark",
      "workbench.preferredLightColorTheme": "Cerberus U-Boat Light",
      "workbench.iconTheme": "cerberus-uboat",
      "python.useEnvironmentsExtension": true,
    });

    for (const theme of pkg.contributes.themes ?? []) {
      expect(fs.existsSync(path.resolve(IDE_ROOT, theme.path))).toBe(true);
    }
    for (const iconTheme of pkg.contributes.iconThemes ?? []) {
      expect(fs.existsSync(path.resolve(IDE_ROOT, iconTheme.path))).toBe(true);
    }
  });
});
