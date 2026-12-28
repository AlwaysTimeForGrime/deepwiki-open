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

  it("returns undefined when no VSCodium installation is found", () => {
    const found = findVSCodiumExecutable({
      env: { PATH: "/usr/bin:/bin" },
      platform: "linux",
      exists: () => false,
    });
    expect(found).toBeUndefined();
  });
});
