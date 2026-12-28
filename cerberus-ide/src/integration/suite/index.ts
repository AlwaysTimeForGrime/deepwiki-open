import * as fs from "node:fs";
import * as path from "node:path";

import Mocha from "mocha";

export async function run(): Promise<void> {
  const mocha = new Mocha({
    ui: "tdd",
    color: true,
    timeout: 15_000,
  });

  const suiteDir = __dirname;
  for (const entry of fs.readdirSync(suiteDir).sort()) {
    if (entry.endsWith(".suite.cjs")) {
      mocha.addFile(path.join(suiteDir, entry));
    }
  }

  await new Promise<void>((resolve, reject) => {
    mocha.run((failures) => {
      if (failures > 0) {
        reject(new Error(`${failures} extension host test(s) failed.`));
      } else {
        resolve();
      }
    });
  });
}
