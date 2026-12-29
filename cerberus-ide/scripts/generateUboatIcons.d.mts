export interface GeneratedIconThemeManifest {
  $schema: string;
  hidesExplorerArrows: boolean;
  file: string;
  folder: string;
  folderExpanded: string;
  rootFolder: string;
  rootFolderExpanded: string;
  iconDefinitions: Record<string, { iconPath: string }>;
  fileExtensions: Record<string, string>;
  fileNames: Record<string, string>;
  folderNames: Record<string, string>;
  folderNamesExpanded: Record<string, string>;
}

export function buildSvgCatalog(): Record<string, string>;
export function buildIconManifest(
  svgNames: string[],
): GeneratedIconThemeManifest;
export function generateUboatIconTheme(): { iconCount: number };
