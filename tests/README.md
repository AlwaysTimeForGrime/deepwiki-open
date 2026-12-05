# Test suites and commands

The repository has separate API and benchmark Python environments. Use the
named Moon tasks below rather than the legacy `tests/run_tests.py` directory
runner; that runner omitted current suites and executed individual files as
scripts instead of using pytest discovery.

## Local offline checks

From the repository root:

```bash
# Offline API, backend, and repository-tool tests
moon run root:api-tests

# Entire deepwiki-bench test suite
moon run root:bench-tests

# ADO read-only MCP tests under Node.js
moon run root:ado-mcp-tests

# API, benchmark, and ADO MCP test suites
moon run root:tests

# All test suites plus the documentation contracts
moon run root:local-checks
```

`root:api-tests` uses `api/` with the `dev` extra. It excludes the integration
directory, provider-calling embedder scripts, and tests marked `network`.
`root:bench-tests` uses `bench/` with its `test` extra. `root:ado-mcp-tests`
runs the read-only ADO MCP tests with Node.js. `root:tests` aggregates all
three suites and does not run provider-backed or live-network Python tests.

The `pytest.ini` configuration applies repository-wide. The API and benchmark
tasks pass explicit paths so pytest does not mix the two environments during
collection or execution.

## Opt-in provider and network tests

Some embedder tests can call configured providers and incur provider usage.
Run them only when the relevant credentials and costs are intended:

```bash
uv run --project api --locked --extra dev python -m pytest \
  tests/integration \
  tests/unit/test_google_embedder.py \
  tests/unit/test_all_embedders.py
```

The public-repository clone test requires an explicit opt-in. In PowerShell:

```powershell
$env:RUN_NETWORK_TESTS = "1"
uv run --project api --locked --extra dev python -m pytest `
  tests/test_repository.py -m network
```

## Manual API smoke test

`tests/api/test_api.py` is a manual streaming client, not an automated pytest
suite. Start the API server first; its default port is `8001`, and the client
uses `PORT` when set:

```bash
uv run --project api --locked --extra dev python tests/api/test_api.py \
  <repo-url> <question>
```

This request may clone a repository and invoke configured model providers.

## CI scope

Azure Pipeline validation runs `tests/test_ado_pr.py`, `root:ado-mcp-tests`, and
the documentation contracts. The GitHub documentation workflow runs the
documentation contracts only. Neither pipeline claims to run the full API and
benchmark suites; use the explicit local tasks above for those suites.
