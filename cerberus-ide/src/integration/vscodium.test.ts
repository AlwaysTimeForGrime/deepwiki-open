import { describe, expect, it } from "vitest";

import { findVSCodiumExecutable } from "./vscodium.js";

describe("findVSCodiumExecutable", () => {
  it("prefers VSCODIUM_EXECUTABLE_PATH when it exists", () => {
    const found = findVSCodiumExecutable({
      env: {
        VSCODIUM_EXECUTABLE_PATH: "C:\\Custom\\VSCodium.exe",
        PATH: "C:\\Other\\bin",
      },
      platform: "win32",
      exists: (candidate) => candidate === "C:\\Custom\\VSCodium.exe",
    });
    expect(found).toBe("C:\\Custom\\VSCodium.exe");
  });

  it("resolves VSCodium.exe from parent of bin/codium.cmd on Windows", () => {
    const cmdDir = "C:\\Users\\ubuntu\\AppData\\Local\\Programs\\VSCodium\\bin";
    const expectedExe =
      "C:\\Users\\ubuntu\\AppData\\Local\\Programs\\VSCodium\\VSCodium.exe";
    const found = findVSCodiumExecutable({
      env: { PATH: `C:\\Windows\\System32;${cmdDir}` },
      platform: "win32",
      exists: (candidate) =>
        candidate === `${cmdDir}\\codium.cmd` || candidate === expectedExe,
    });
    expect(found).toBe(expectedExe);
  });

  it("prefers local custom .vscodium build ahead of global PATH", () => {
    const repoRoot = "C:\\Projects\\Cerberus";
    const localExe = `${repoRoot}\\.vscodium\\VSCode-win32-x64\\VSCodium.exe`;
    const globalDir = "C:\\Global\\VSCodium";
    const found = findVSCodiumExecutable({
      env: { PATH: globalDir },
      platform: "win32",
      preferredRoots: [repoRoot],
      exists: (candidate) =>
        candidate === localExe || candidate === `${globalDir}\\VSCodium.exe`,
    });
    expect(found).toBe(localExe);
  });

  it("prefers Cerberus.exe over VSCodium.exe in .vscodium and respects CERBERUS_EXECUTABLE_PATH", () => {
    const envFound = findVSCodiumExecutable({
      env: {
        CERBERUS_EXECUTABLE_PATH: "C:\\Custom\\Cerberus.exe",
        VSCODIUM_EXECUTABLE_PATH: "C:\\Custom\\VSCodium.exe",
      },
      platform: "win32",
      exists: () => true,
    });
    expect(envFound).toBe("C:\\Custom\\Cerberus.exe");

    const repoRoot = "C:\\Projects\\Cerberus";
    const cerberusExe = `${repoRoot}\\.vscodium\\VSCode-win32-x64\\Cerberus.exe`;
    const vscodiumExe = `${repoRoot}\\.vscodium\\VSCode-win32-x64\\VSCodium.exe`;
    const found = findVSCodiumExecutable({
      env: { PATH: "" },
      platform: "win32",
      preferredRoots: [repoRoot],
      exists: (candidate) =>
        candidate === cerberusExe || candidate === vscodiumExe,
    });
    expect(found).toBe(cerberusExe);
  });

  it("returns undefined when no VSCodium installation is found", () => {
    const found = findVSCodiumExecutable({
      env: { PATH: "/usr/bin:/bin" },
      platform: "linux",
      exists: () => false,
    });
    expect(found).toBeUndefined();
  });
});
