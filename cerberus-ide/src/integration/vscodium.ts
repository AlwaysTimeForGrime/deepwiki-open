import * as fs from "node:fs";
import * as path from "node:path";

export interface ResolveVSCodiumOptions {
  readonly env?: Readonly<Record<string, string | undefined>>;
  readonly platform?: NodeJS.Platform;
  readonly preferredRoots?: readonly string[];
  readonly exists?: (candidate: string) => boolean;
}

/**
 * Locate the real Electron executable for Cerberus / VSCodium so
 * `@vscode/test-electron` launches directly without passing through CLI shims.
 */
export function findVSCodiumExecutable(
  options: ResolveVSCodiumOptions = {},
): string | undefined {
  const env = options.env ?? process.env;
  const platform = options.platform ?? process.platform;
  const exists = options.exists ?? fs.existsSync;

  for (const key of ["CERBERUS_EXECUTABLE_PATH", "VSCODIUM_EXECUTABLE_PATH"]) {
    const override = env[key]?.trim();
    if (override && exists(override)) {
      return override;
    }
  }

  const winBrands: readonly [string, string][] = [
    ["Cerberus.exe", "cerberus.cmd"],
    ["VSCodium.exe", "codium.cmd"],
  ];
  const posixBins = ["cerberus", "codium"] as const;

  const pathOps = platform === "win32" ? path.win32 : path.posix;
  for (const root of options.preferredRoots ?? []) {
    const buildRoots =
      platform === "win32"
        ? [
            pathOps.join(root, ".vscodium", "VSCode-win32-x64"),
            pathOps.resolve(root, "..", "vscodium", "VSCode-win32-x64"),
          ]
        : [
            pathOps.join(root, ".vscodium", "VSCode-linux-x64"),
            pathOps.resolve(root, "..", "vscodium", "VSCode-linux-x64"),
          ];
    for (const buildRoot of buildRoots) {
      if (platform === "win32") {
        for (const [exeName] of winBrands) {
          const candidate = pathOps.join(buildRoot, exeName);
          if (exists(candidate)) {
            return candidate;
          }
        }
      } else {
        for (const binName of posixBins) {
          const candidate = pathOps.join(buildRoot, binName);
          if (exists(candidate)) {
            return candidate;
          }
        }
      }
    }
  }

  const pathEnv = env["PATH"] ?? env["Path"] ?? "";
  const separator = platform === "win32" ? ";" : ":";

  for (const rawDir of pathEnv.split(separator)) {
    const dir = rawDir.trim();
    if (!dir) {
      continue;
    }
    if (platform === "win32") {
      for (const [exeName, cmdName] of winBrands) {
        const directExe = pathOps.join(dir, exeName);
        if (exists(directExe)) {
          return directExe;
        }
        if (exists(pathOps.join(dir, cmdName))) {
          const parentExe = pathOps.resolve(dir, "..", exeName);
          if (exists(parentExe)) {
            return parentExe;
          }
        }
      }
    } else {
      for (const binName of posixBins) {
        const binPath = pathOps.join(dir, binName);
        if (exists(binPath)) {
          return binPath;
        }
      }
    }
  }

  return undefined;
}
