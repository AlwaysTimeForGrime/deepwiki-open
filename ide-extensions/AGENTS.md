# ide-extensions

Moon-managed extension & native helper bootstrap, VSIX packaging, and private `.vsix` side-loading for Cerberus IDE.

- `manifest.json`: Pinned `AlwaysTimeForGrime` fork `{ repo, commit }` definitions (`python-environment-tools`, `vscode-python`, `vscode-python-environments`) staged under `.extensions/src/`.
- `.extensions/local.json`: Optional gitignored `{ "<id>": "<local-path>" }` overrides for external checkouts.
- `.extensions/private/*.vsix`: Gitignored drop directory for prebundled `.vsix` extensions (such as Pylance) unpacked into `.vscodium/VSCode-win32-x64/resources/app/extensions/` via `moon run ide-extensions:sync`.