/** Deterministic generator for Cerberus U-Boat 16x16 transparent SVG icons and uboat-icon-theme.json. */

import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const SCRIPT_DIR = path.dirname(fileURLToPath(import.meta.url));
const IDE_ROOT = path.resolve(SCRIPT_DIR, "..");
const THEME_DIR = path.join(IDE_ROOT, "themes", "uboat");
const ICONS_DIR = path.join(THEME_DIR, "icons");

const P = {
  hullDark: "#0d161b",
  slateDeep: "#152127",
  conning: "#1c2a30",
  steelMid: "#2d3940",
  steelRim: "#444f56",
  bone: "#e8e3de",
  boneMuted: "#cbc4bb",
  pewter: "#7e7973",
  crimson: "#d14d41",
  teal: "#7fb3a6",
  brass: "#d4a259",
  sage: "#9bb88c",
  azure: "#82a4c2",
};

function wrapSvg(body) {
  return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16" fill="none">\n${body}\n</svg>\n`;
}

function plateDoc(accent, innerSvg) {
  return wrapSvg(
    [
      `  <path d="M2.5 1.5H10.5L13.5 4.5V14.5H2.5Z" fill="${P.conning}" stroke="${P.steelRim}" stroke-width="1"/>`,
      `  <path d="M10.5 1.5V4.5H13.5" stroke="${P.steelRim}" stroke-width="1"/>`,
      `  <rect x="2.5" y="12.5" width="11" height="2" fill="${accent}" opacity="0.9"/>`,
      innerSvg,
    ]
      .filter(Boolean)
      .join("\n"),
  );
}

/** Draw clean 3x5 vector letters centered inside a naval doc plate (OS-independent). */
const GLYPH_3X5 = {
  A: ["010", "101", "111", "101", "101"],
  B: ["110", "101", "110", "101", "110"],
  C: ["011", "100", "100", "100", "011"],
  D: ["110", "101", "101", "101", "110"],
  E: ["111", "100", "110", "100", "111"],
  F: ["111", "100", "110", "100", "100"],
  G: ["011", "100", "101", "101", "011"],
  H: ["101", "101", "111", "101", "101"],
  I: ["111", "010", "010", "010", "111"],
  J: ["001", "001", "001", "101", "010"],
  K: ["101", "101", "110", "101", "101"],
  L: ["100", "100", "100", "100", "111"],
  M: ["101", "111", "111", "101", "101"],
  N: ["101", "111", "111", "111", "101"],
  O: ["010", "101", "101", "101", "010"],
  P: ["110", "101", "110", "100", "100"],
  Q: ["010", "101", "101", "111", "011"],
  R: ["110", "101", "110", "101", "101"],
  S: ["011", "100", "010", "001", "110"],
  T: ["111", "010", "010", "010", "010"],
  U: ["101", "101", "101", "101", "010"],
  V: ["101", "101", "101", "010", "010"],
  W: ["101", "101", "111", "111", "101"],
  X: ["101", "101", "010", "101", "101"],
  Y: ["101", "101", "010", "010", "010"],
  Z: ["111", "001", "010", "100", "111"],
  "+": ["000", "010", "111", "010", "000"],
  "#": ["000", "101", "111", "101", "000"],
  "{": ["011", "010", "100", "010", "011"],
  "}": ["110", "010", "001", "010", "110"],
};

function renderMicroTag(label, color = P.bone) {
  const chars = [...label.toUpperCase()].slice(0, 2);
  const startX = chars.length === 1 ? 6.5 : 4.2;
  const rects = [];
  chars.forEach((ch, idx) => {
    const grid = GLYPH_3X5[ch];
    if (!grid) return;
    const ox = startX + idx * 4.2;
    const oy = 5.5;
    for (let r = 0; r < 5; r += 1) {
      for (let c = 0; c < 3; c += 1) {
        if (grid[r][c] === "1") {
          rects.push(
            `  <rect x="${(ox + c * 1.1).toFixed(1)}" y="${(oy + r * 1.1).toFixed(1)}" width="1.1" height="1.1" fill="${color}"/>`,
          );
        }
      }
    }
  });
  return rects.join("\n");
}

function folderSvg({ open = false, stripe = P.brass, emblem = "" }) {
  const fill = open ? P.slateDeep : P.conning;
  const frontTab = open
    ? `  <path d="M1.5 6H14.5L13.5 13H1.5Z" fill="${P.steelMid}" stroke="${P.steelRim}" stroke-width="1"/>`
    : `  <path d="M1.5 3.5H6L7.3 5H14.5V13H1.5Z" fill="${fill}" stroke="${P.steelRim}" stroke-width="1"/>`;
  const shellBack = open
    ? `  <path d="M1.5 3.5H6L7.3 5H13.5V6H1.5Z" fill="${P.conning}" stroke="${P.steelRim}" stroke-width="1"/>`
    : "";
  return wrapSvg(
    [
      shellBack,
      frontTab,
      `  <rect x="2.5" y="11" width="11" height="1.4" fill="${stripe}"/>`,
      emblem,
    ]
      .filter(Boolean)
      .join("\n"),
  );
}

export function buildSvgCatalog() {
  return {
    "cerberus.svg": wrapSvg(
      [
        `  <path d="M2 2.5L5.2 5.2L8 2L10.8 5.2L14 2.5L13 9.5L8 14.5L3 9.5Z" fill="${P.conning}" stroke="${P.boneMuted}" stroke-width="1.1" stroke-linejoin="round"/>`,
        `  <path d="M5.5 7.2L8 11.8L10.5 7.2" stroke="${P.bone}" stroke-width="1.1" stroke-linejoin="round"/>`,
        `  <circle cx="8" cy="7.2" r="1.4" fill="${P.crimson}"/>`,
      ].join("\n"),
    ),
    "cerberus-open.svg": wrapSvg(
      [
        `  <path d="M2 2.5L5.2 5.2L8 2L10.8 5.2L14 2.5L13 9.5L8 14.5L3 9.5Z" fill="${P.slateDeep}" stroke="${P.crimson}" stroke-width="1.1" stroke-linejoin="round"/>`,
        `  <path d="M5.5 7.2L8 11.8L10.5 7.2" stroke="${P.bone}" stroke-width="1.1" stroke-linejoin="round"/>`,
        `  <circle cx="8" cy="7.2" r="1.6" fill="${P.crimson}"/>`,
      ].join("\n"),
    ),
    "reflex.svg": wrapSvg(
      [
        `  <circle cx="8" cy="8" r="6" fill="${P.conning}" stroke="${P.boneMuted}" stroke-width="1.1"/>`,
        `  <circle cx="8" cy="8" r="3.4" stroke="${P.steelRim}" stroke-width="0.9"/>`,
        `  <path d="M8 1.5V5M8 11V14.5M1.5 8H5M11 8H14.5" stroke="${P.bone}" stroke-width="1.1"/>`,
        `  <circle cx="8" cy="8" r="1.6" fill="${P.crimson}"/>`,
      ].join("\n"),
    ),
    "graph.svg": plateDoc(
      P.teal,
      [
        `  <path d="M5 6.5L10.5 5.2M5 6.5L9.5 10.5M10.5 5.2L9.5 10.5" stroke="${P.boneMuted}" stroke-width="1"/>`,
        `  <circle cx="5" cy="6.5" r="1.4" fill="${P.teal}"/>`,
        `  <circle cx="10.5" cy="5.2" r="1.3" fill="${P.crimson}"/>`,
        `  <circle cx="9.5" cy="10.5" r="1.3" fill="${P.bone}"/>`,
      ].join("\n"),
    ),
    "moon.svg": plateDoc(
      P.azure,
      `  <path d="M9.6 4.4A3.6 3.6 0 1 0 11.4 10.2A2.9 2.9 0 1 1 9.6 4.4Z" fill="${P.bone}"/>`,
    ),
    "agents.svg": plateDoc(
      P.crimson,
      [
        `  <path d="M4.5 9.8L8 6.6L11.5 9.8" stroke="${P.brass}" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round"/>`,
        `  <path d="M5.2 7.2L8 4.4L10.8 7.2" stroke="${P.bone}" stroke-width="1.2" stroke-linecap="round" stroke-linejoin="round"/>`,
        `  <circle cx="8" cy="10.2" r="1" fill="${P.crimson}"/>`,
      ].join("\n"),
    ),
    "myst.svg": plateDoc(
      P.azure,
      `  <path d="M8 3.8L11.2 7.6L8 11.4L4.8 7.6Z" fill="${P.slateDeep}" stroke="${P.azure}" stroke-width="1.1"/>\n  <circle cx="8" cy="7.6" r="1" fill="${P.bone}"/>`,
    ),
    "pyproject.svg": plateDoc(P.teal, renderMicroTag("UV", P.teal)),
    "lock.svg": plateDoc(
      P.pewter,
      [
        `  <rect x="5.3" y="6.8" width="5.4" height="4.2" rx="0.7" fill="${P.boneMuted}"/>`,
        `  <path d="M6.4 6.8V5.5A1.6 1.6 0 0 1 9.6 5.5V6.8" stroke="${P.bone}" stroke-width="1.1"/>`,
      ].join("\n"),
    ),
    "package.svg": plateDoc(P.sage, renderMicroTag("PK", P.bone)),
    "tsconfig.svg": plateDoc(P.azure, renderMicroTag("TC", P.azure)),
    "cargo.svg": plateDoc(P.brass, renderMicroTag("CR", P.brass)),
    "docker.svg": plateDoc(P.azure, renderMicroTag("DK", P.azure)),
    "git.svg": plateDoc(
      P.crimson,
      [
        `  <path d="M5.5 5V10.5M5.5 7.5L9.8 6" stroke="${P.bone}" stroke-width="1.1"/>`,
        `  <circle cx="5.5" cy="5" r="1.1" fill="${P.crimson}"/>`,
        `  <circle cx="9.8" cy="6" r="1.1" fill="${P.crimson}"/>`,
        `  <circle cx="5.5" cy="10.5" r="1.1" fill="${P.bone}"/>`,
      ].join("\n"),
    ),
    "env.svg": plateDoc(
      P.brass,
      `  <circle cx="8" cy="7.4" r="2.2" stroke="${P.brass}" stroke-width="1.2"/>\n  <circle cx="8" cy="7.4" r="0.8" fill="${P.bone}"/>`,
    ),
    "readme.svg": plateDoc(
      P.boneMuted,
      `  <circle cx="8" cy="5.2" r="0.8" fill="${P.bone}"/>\n  <rect x="7.3" y="6.8" width="1.4" height="4" fill="${P.bone}"/>`,
    ),
    "license.svg": plateDoc(
      P.brass,
      `  <circle cx="8" cy="6.6" r="2.1" stroke="${P.brass}" stroke-width="1.1"/>\n  <path d="M6.8 8.6L6.2 11.4L8 10.4L9.8 11.4L9.2 8.6" stroke="${P.bone}" stroke-width="1"/>`,
    ),
    "file.svg": plateDoc(
      P.steelRim,
      `  <path d="M4.5 6H11M4.5 8.5H9.5" stroke="${P.boneMuted}" stroke-width="1.1"/>`,
    ),
    "py.svg": plateDoc(P.teal, renderMicroTag("PY", P.bone)),
    "ts.svg": plateDoc(P.azure, renderMicroTag("TS", P.azure)),
    "tsx.svg": plateDoc(P.azure, renderMicroTag("TX", P.teal)),
    "js.svg": plateDoc(P.brass, renderMicroTag("JS", P.brass)),
    "jsx.svg": plateDoc(P.brass, renderMicroTag("JX", P.brass)),
    "rs.svg": plateDoc(P.crimson, renderMicroTag("RS", P.crimson)),
    "go.svg": plateDoc(P.teal, renderMicroTag("GO", P.teal)),
    "cpp.svg": plateDoc(P.azure, renderMicroTag("C+", P.bone)),
    "cs.svg": plateDoc(P.sage, renderMicroTag("C#", P.sage)),
    "json.svg": plateDoc(P.brass, renderMicroTag("{}", P.bone)),
    "yaml.svg": plateDoc(P.crimson, renderMicroTag("YM", P.boneMuted)),
    "toml.svg": plateDoc(P.brass, renderMicroTag("TM", P.bone)),
    "xml.svg": plateDoc(P.teal, renderMicroTag("XM", P.boneMuted)),
    "sql.svg": plateDoc(P.azure, renderMicroTag("SQ", P.azure)),
    "db.svg": plateDoc(
      P.teal,
      [
        `  <ellipse cx="8" cy="5.4" rx="3.4" ry="1.3" stroke="${P.teal}" stroke-width="1"/>`,
        `  <path d="M4.6 5.4V9.8C4.6 10.6 6.1 11.1 8 11.1C9.9 11.1 11.4 10.6 11.4 9.8V5.4" stroke="${P.boneMuted}" stroke-width="1"/>`,
      ].join("\n"),
    ),
    "md.svg": plateDoc(P.boneMuted, renderMicroTag("MD", P.bone)),
    "html.svg": plateDoc(P.crimson, renderMicroTag("HT", P.crimson)),
    "css.svg": plateDoc(P.azure, renderMicroTag("CS", P.azure)),
    "sh.svg": plateDoc(
      P.sage,
      `  <path d="M4.5 6L7.5 8L4.5 10M8.2 10H11" stroke="${P.sage}" stroke-width="1.2" stroke-linecap="round" stroke-linejoin="round"/>`,
    ),
    "svg.svg": plateDoc(
      P.teal,
      `  <path d="M4.5 9.8C6 5.5 10 5.5 11.5 9.8" stroke="${P.teal}" stroke-width="1.2"/>\n  <circle cx="4.5" cy="9.8" r="1" fill="${P.crimson}"/>\n  <circle cx="11.5" cy="9.8" r="1" fill="${P.crimson}"/>`,
    ),
    "png.svg": plateDoc(
      P.sage,
      `  <path d="M4.2 10.4L6.8 7.5L8.8 9.5L10.3 8.2L11.8 10.4Z" fill="${P.boneMuted}"/>`,
    ),

    // Naval bulkhead folders
    "folder.svg": folderSvg({ open: false, stripe: P.steelRim }),
    "folder-open.svg": folderSvg({ open: true, stripe: P.boneMuted }),
    "folder-reflex.svg": folderSvg({
      open: false,
      stripe: P.crimson,
      emblem: `  <circle cx="8" cy="8.2" r="1.8" stroke="${P.bone}" stroke-width="0.9"/><circle cx="8" cy="8.2" r="0.7" fill="${P.crimson}"/>`,
    }),
    "folder-reflex-open.svg": folderSvg({
      open: true,
      stripe: P.crimson,
      emblem: `  <circle cx="8" cy="8.8" r="1.8" stroke="${P.bone}" stroke-width="0.9"/><circle cx="8" cy="8.8" r="0.7" fill="${P.crimson}"/>`,
    }),
    "folder-bench.svg": folderSvg({ open: false, stripe: P.brass }),
    "folder-bench-open.svg": folderSvg({ open: true, stripe: P.brass }),
    "folder-guardian.svg": folderSvg({ open: false, stripe: P.sage }),
    "folder-guardian-open.svg": folderSvg({ open: true, stripe: P.sage }),
    "folder-inference.svg": folderSvg({ open: false, stripe: P.teal }),
    "folder-inference-open.svg": folderSvg({ open: true, stripe: P.teal }),
    "folder-ide.svg": folderSvg({ open: false, stripe: P.azure }),
    "folder-ide-open.svg": folderSvg({ open: true, stripe: P.azure }),
    "folder-src.svg": folderSvg({ open: false, stripe: P.teal }),
    "folder-src-open.svg": folderSvg({ open: true, stripe: P.teal }),
    "folder-tests.svg": folderSvg({ open: false, stripe: P.sage }),
    "folder-tests-open.svg": folderSvg({ open: true, stripe: P.sage }),
    "folder-docs.svg": folderSvg({ open: false, stripe: P.azure }),
    "folder-docs-open.svg": folderSvg({ open: true, stripe: P.azure }),
    "folder-scripts.svg": folderSvg({ open: false, stripe: P.brass }),
    "folder-scripts-open.svg": folderSvg({ open: true, stripe: P.brass }),
    "folder-git.svg": folderSvg({ open: false, stripe: P.crimson }),
    "folder-git-open.svg": folderSvg({ open: true, stripe: P.crimson }),
    "folder-deps.svg": folderSvg({ open: false, stripe: P.pewter }),
    "folder-deps-open.svg": folderSvg({ open: true, stripe: P.pewter }),
  };
}

export function buildIconManifest(svgNames) {
  const iconDefinitions = {};
  for (const fileName of svgNames) {
    const key = `_${path.basename(fileName, ".svg")}`;
    iconDefinitions[key] = { iconPath: `./icons/${fileName}` };
  }

  return {
    $schema: "vscode://schemas/icon-theme",
    hidesExplorerArrows: false,
    iconDefinitions,
    file: "_file",
    folder: "_folder",
    folderExpanded: "_folder-open",
    rootFolder: "_cerberus",
    rootFolderExpanded: "_cerberus-open",
    fileExtensions: {
      py: "_py",
      pyi: "_py",
      pyw: "_py",
      ts: "_ts",
      mts: "_ts",
      cts: "_ts",
      tsx: "_tsx",
      js: "_js",
      mjs: "_js",
      cjs: "_js",
      jsx: "_jsx",
      rs: "_rs",
      go: "_go",
      cpp: "_cpp",
      cc: "_cpp",
      cxx: "_cpp",
      c: "_cpp",
      h: "_cpp",
      hpp: "_cpp",
      cs: "_cs",
      json: "_json",
      jsonc: "_json",
      yaml: "_yaml",
      yml: "_yaml",
      toml: "_toml",
      xml: "_xml",
      sql: "_sql",
      cypher: "_graph",
      cql: "_graph",
      rl: "_db",
      scip: "_graph",
      sqlite: "_db",
      db: "_db",
      "myst.md": "_myst",
      md: "_md",
      markdown: "_md",
      html: "_html",
      htm: "_html",
      css: "_css",
      scss: "_css",
      sh: "_sh",
      bash: "_sh",
      ps1: "_sh",
      psm1: "_sh",
      bat: "_sh",
      cmd: "_sh",
      svg: "_svg",
      png: "_png",
      jpg: "_png",
      jpeg: "_png",
      webp: "_png",
      ico: "_png",
      vsix: "_package",
      patch: "_git",
    },
    fileNames: {
      "package.json": "_package",
      "package-lock.json": "_lock",
      "tsconfig.json": "_tsconfig",
      "pyproject.toml": "_pyproject",
      "uv.lock": "_lock",
      "Cargo.toml": "_cargo",
      "Cargo.lock": "_lock",
      "moon.yml": "_moon",
      "moon.yaml": "_moon",
      "AGENTS.md": "_agents",
      "README.md": "_readme",
      LICENSE: "_license",
      "LICENSE.txt": "_license",
      Dockerfile: "_docker",
      ".gitignore": "_git",
      ".gitattributes": "_git",
      ".env": "_env",
      ".env.example": "_env",
      "cerberus.yml": "_cerberus",
      "cerberus.code-workspace": "_cerberus",
      "reflex.cypher": "_reflex",
      "schema.cypher": "_graph",
      "build.py": "_reflex",
    },
    folderNames: {
      reflex: "_folder-reflex",
      "reflex-web": "_folder-reflex",
      bench: "_folder-bench",
      guardian: "_folder-guardian",
      inference: "_folder-inference",
      "cerberus-ide": "_folder-ide",
      "codium-shell": "_folder-ide",
      "ide-extensions": "_folder-ide",
      src: "_folder-src",
      source: "_folder-src",
      test: "_folder-tests",
      tests: "_folder-tests",
      docs: "_folder-docs",
      scripts: "_folder-scripts",
      ".git": "_folder-git",
      ".github": "_folder-git",
      ".vscode": "_folder-ide",
      ".venv": "_folder-deps",
      node_modules: "_folder-deps",
      dist: "_folder-deps",
      build: "_folder-scripts",
    },
    folderNamesExpanded: {
      reflex: "_folder-reflex-open",
      "reflex-web": "_folder-reflex-open",
      bench: "_folder-bench-open",
      guardian: "_folder-guardian-open",
      inference: "_folder-inference-open",
      "cerberus-ide": "_folder-ide-open",
      "codium-shell": "_folder-ide-open",
      "ide-extensions": "_folder-ide-open",
      src: "_folder-src-open",
      source: "_folder-src-open",
      test: "_folder-tests-open",
      tests: "_folder-tests-open",
      docs: "_folder-docs-open",
      scripts: "_folder-scripts-open",
      ".git": "_folder-git-open",
      ".github": "_folder-git-open",
      ".vscode": "_folder-ide-open",
      ".venv": "_folder-deps-open",
      node_modules: "_folder-deps-open",
      dist: "_folder-deps-open",
      build: "_folder-scripts-open",
    },
  };
}

export function generateUboatIconTheme() {
  const catalog = buildSvgCatalog();
  fs.mkdirSync(ICONS_DIR, { recursive: true });

  for (const existing of fs.readdirSync(ICONS_DIR)) {
    if (existing.endsWith(".svg")) {
      fs.unlinkSync(path.join(ICONS_DIR, existing));
    }
  }

  const names = Object.keys(catalog).sort();
  for (const fileName of names) {
    fs.writeFileSync(
      path.join(ICONS_DIR, fileName),
      catalog[fileName],
      "utf-8",
    );
  }

  const manifest = buildIconManifest(names);
  fs.writeFileSync(
    path.join(THEME_DIR, "uboat-icon-theme.json"),
    `${JSON.stringify(manifest, null, 2)}\n`,
    "utf-8",
  );
  return { iconCount: names.length };
}

if (
  process.argv[1] &&
  path.resolve(process.argv[1]) === path.resolve(fileURLToPath(import.meta.url))
) {
  const res = generateUboatIconTheme();
  console.log(
    `[cerberus-ide] Generated ${res.iconCount} U-Boat SVG icons cleanly.`,
  );
}
