# ide-extensions

Moon-managed extension bootstrap, VSIX packaging, and private `.vsix` side-loading for Cerberus IDE.

- `manifest.json`: Pinned extension fork `{ id, dir, repo, commit }` definitions fetched into gitignored `.extensions/src/`.
- `.extensions/local.json`: Optional gitignored `{ "<extension.id>": "<local-path>" }` overrides for live local fork builds.
- `.extensions/private/*.vsix`: Gitignored drop directory for prebundled proprietary `.vsix` extensions (such as Pylance) unpacked into `.vscodium/VSCode-win32-x64/resources/app/extensions/` via `moon run ide-extensions:sync`.