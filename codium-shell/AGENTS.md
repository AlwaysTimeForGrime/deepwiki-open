# codium-shell

Moon-managed VSCodium overlay and Windows desktop build orchestrator.

- `upstream.json`: Pinned `VSCodium/vscodium` commit fetched cleanly via `curl.exe | tar.exe` when bootstrapping.
- `overlays/no_spectre.props`: Disables `/Qspectre` for local Windows native `.node` addons via `ForceImportBeforeCppProps`.
- `scripts/cli.mjs`: Implements `doctor`, `bootstrap`, `sync`, and `build` without mutating global `.npmrc` or system `PATH`.
