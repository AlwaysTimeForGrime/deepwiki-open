import { loadSeedFile, type Ecosystem } from "./data.ts";

export interface Seed {
  ecosystem: Ecosystem;
  name: string;
  primitives: string;
  reason: string;
}

/** The seed libraries, keyed ``ecosystem:name``. */
export async function loadSeeds(): Promise<Map<string, Seed>> {
  const file = await loadSeedFile();
  return new Map(
    file.seeds.map((seed) => {
      const ecosystem: Ecosystem = seed.system === "NPM" ? "npm" : "pypi";
      return [`${ecosystem}:${seed.name}`, { ecosystem, name: seed.name, primitives: seed.primitives, reason: seed.reason }];
    }),
  );
}
