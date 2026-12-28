import * as fs from "node:fs";
import * as path from "node:path";

export interface ResolveVSCodiumOptions {
  readonly env?: Readonly<Record<string, string | undefined>>;
  readonly platform?: NodeJS.Platform;
  readonly preferredRoots?: readonly string[];
  readonly exists?: (candidate: string) => boolean;
}

/**
 * Locate the real Electron executable for VSCodium so `@vscode/test-electron`
 * launches directly without passing through `bin/codium.cmd` CLI shims.
 */
export function findVSCodiumExecutable(
  options: ResolveVSCodiumOptions = {},
): string | undefined {
  const env = options.env ?? process.env;
  const platform = options.platform ?? process.platform;
  const exists = options.exists ?? fs.existsSync;

  const override = env["VSCODIUM_EXECUTABLE_PATH"]?.trim();
  if (override && exists(override)) {
    return override;
  }

  const pathOps = platform === "win32" ? path.win32 : path.posix;
  for (const root of options.preferredRoots ?? []) {
    const localCandidates =
      platform === "win32"
        ? [
            pathOps.join(root, ".vscodium", "VSCode-win32-x64", "VSCodium.exe"),
            pathOps.resolve(
              root,
              "..",
              "vscodium",
              "VSCode-win32-x64",
              "VSCodium.exe",
            ),
          ]
        : [
            pathOps.join(root, ".vscodium", "VSCode-linux-x64", "codium"),
            pathOps.resolve(
              root,
              "..",
              "vscodium",
              "VSCode-linux-x64",
              "codium",
            ),
          ];
    for (const candidate of localCandidates) {
      if (exists(candidate)) {
        return candidate;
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
      const directExe = pathOps.join(dir, "VSCodium.exe");
      if (exists(directExe)) {
        return directExe;
      }
      if (exists(pathOps.join(dir, "codium.cmd"))) {
        const parentExe = pathOps.resolve(dir, "..", "VSCodium.exe");
        if (exists(parentExe)) {
          return parentExe;
        }
      }
    } else {
      const codiumBin = pathOps.join(dir, "codium");
      if (exists(codiumBin)) {
        return codiumBin;
      }
    }
  }

  return undefined;
}
