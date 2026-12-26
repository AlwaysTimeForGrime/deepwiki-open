import { defineConfig } from "vitest/config";

export default defineConfig({
  test: {
    include: ["tests/**/*.test.ts", "examples/*/app/tests/**/*.test.ts"],
    environment: "node",
  },
});
