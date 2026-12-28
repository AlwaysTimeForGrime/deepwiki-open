/** Pure extension identity and status formatting (free of ``vscode`` host imports). */

export const EXTENSION_ID = "cerberus-ide";
export const STATUS_COMMAND_ID = "cerberus.showStatus";

export interface IdeExtensionStatus {
  readonly extensionId: string;
  readonly hostVersion: string;
  readonly workspaceCount: number;
}

export function formatExtensionStatus(status: IdeExtensionStatus): string {
  return `${status.extensionId} ready (host ${status.hostVersion}, workspaces: ${status.workspaceCount})`;
}
