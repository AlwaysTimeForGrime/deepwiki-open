# cerberus-ide

VSCodium extension project for the Cerberus ML IDE shell.

- Task runner: configured in `cerberus-ide/moon.yml` (`build`, `typecheck`, `lint`, `format-check`, `test`, `test-integration`, `tests`).
- Keep pure extension logic decoupled from the `vscode` API module so unit suites run headless in `vitest`, while `test-integration` exercises the real VSCodium Extension Host.
