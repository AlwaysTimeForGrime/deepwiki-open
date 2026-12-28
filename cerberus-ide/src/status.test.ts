import { describe, expect, it } from "vitest";

import {
  EXTENSION_ID,
  STATUS_COMMAND_ID,
  formatExtensionStatus,
} from "./status.js";

describe("cerberus-ide status helpers", () => {
  it("formats extension status cleanly without vscode runtime", () => {
    expect(EXTENSION_ID).toBe("cerberus-ide");
    expect(STATUS_COMMAND_ID).toBe("cerberus.showStatus");
    expect(
      formatExtensionStatus({
        extensionId: "cerberus.cerberus-ide",
        hostVersion: "1.143.17232",
        workspaceCount: 1,
      }),
    ).toBe("cerberus.cerberus-ide ready (host 1.143.17232, workspaces: 1)");
  });
});
