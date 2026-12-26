import { describe, expect, it } from "vitest";
import {
  matchName,
  packagePath,
  parseLine,
  parsePackagePath,
  parseShard,
  shardOf,
} from "../src/search-format.ts";

describe("parseLine", () => {
  it("reads an exposed, drawn package", () => {
    expect(parseLine("ethers\tn\t1\t1\t42\t16164\t")).toEqual({
      name: "ethers",
      ecosystem: "npm",
      distance: 1,
      drawn: true,
      target: 42,
      dependents: 16164,
      spam: false,
    });
  });

  it("reads an unexposed package that is not drawn", () => {
    expect(parseLine("leaf\tp\t\t0\t\t0\t")).toEqual({
      name: "leaf",
      ecosystem: "pypi",
      distance: null,
      drawn: false,
      target: null,
      dependents: 0,
      spam: false,
    });
  });

  it("reads a package left out as spam", () => {
    expect(parseLine("teanager\tn\t\t0\t\t0\ts")).toMatchObject({ name: "teanager", spam: true, target: null });
  });

  it("skips blank and malformed lines", () => {
    expect(parseLine("")).toBeNull();
    expect(parseLine("name\tx\t1\t1\t2\t3")).toBeNull();
    expect(parseShard("a\tn\t\t0\t\t0\n\nb\tp\t2\t1\t7\t9\n")).toHaveLength(2);
  });
});

describe("shardOf", () => {
  const starts = ["", "b", "fa", "z"];

  it("finds the last shard starting at or before the key", () => {
    expect(shardOf(starts, "a")).toBe(0);
    expect(shardOf(starts, "b")).toBe(1);
    expect(shardOf(starts, "ezz")).toBe(1);
    expect(shardOf(starts, "fa")).toBe(2);
    expect(shardOf(starts, "zz")).toBe(3);
  });
});

describe("matchName", () => {
  const hits = parseShard(
    ["Flask\tp\t\t1\t1\t10", "flask\tn\t2\t1\t2\t3", "flask\tp\t\t1\t3\t5", "flasks\tp\t\t0\t\t0"].join("\n"),
  );

  it("matches case-insensitively with the exact case first", () => {
    expect(matchName(hits, "flask").map((hit) => [hit.name, hit.ecosystem])).toEqual([
      ["flask", "pypi"],
      ["flask", "npm"],
      ["Flask", "pypi"],
    ]);
  });

  it("keeps to one ecosystem when asked", () => {
    expect(matchName(hits, "Flask", "pypi").map((hit) => hit.name)).toEqual(["Flask", "flask"]);
    expect(matchName(hits, "nope")).toEqual([]);
  });
});

describe("package paths", () => {
  it("keeps a scope readable and round-trips", () => {
    expect(packagePath("npm", "@noble/curves")).toBe("/npm/@noble/curves");
    expect(parsePackagePath("/npm/@noble/curves")).toEqual({ ecosystem: "npm", name: "@noble/curves" });
    expect(parsePackagePath("/npm/%40noble/curves")).toEqual({ ecosystem: "npm", name: "@noble/curves" });
  });

  it("escapes characters a path cannot hold", () => {
    const name = "zope.interface#odd name";
    expect(parsePackagePath(packagePath("pypi", name))).toEqual({ ecosystem: "pypi", name });
  });

  it("names no package for other paths or broken escapes", () => {
    expect(parsePackagePath("/")).toBeNull();
    expect(parsePackagePath("/cargo/serde")).toBeNull();
    expect(parsePackagePath("/npm/")).toBeNull();
    expect(parsePackagePath("/npm/%E0%A4%A")).toBeNull();
  });
});
