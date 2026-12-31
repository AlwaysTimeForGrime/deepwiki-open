# Cerberus

Cerberus is a **local-first engineering intelligence layer**, beginning with Python. It builds toward a rebuildable, type-aware intermediate representation (IR) of a repository by joining symbol identities, concrete syntax, and language-tool results. The aim is to give engineering agents a dependable factual substrate, so they can ask the repository directly instead of reconstructing its structure from source files each time.

## The core idea

Cerberus combines complementary evidence:

- **SCIP** provides indexed symbol identities and occurrences.
- **Concrete syntax (cAST)** grounds symbols and relationships in source constructs and locations.
- **Language servers and type checkers**, including Pyrefly in the Python direction, contribute resolved references, type information, and other supported answers.

Cerberus joins these into a repository IR with explicit relationship semantics. Its graph is derived state: change the code and rebuild the representation. The graph is for established facts and deriving conclusions from *facts*, eliminating the need for confidence scoring or model-generated guesses. No probabilistic edge is promoted to fact merely because a model considers it likely.

The intended contract is that agents can rely on admitted facts without independently rechecking each claim. When evidence is missing or a relationship cannot be resolved, Cerberus preserves that limit as **UNABLE**.

## A funnel for engineering questions

Cerberus is designed to route questions through progressively more capable and costly stages:

1. Query the factual IR directly for a fast answer when the graph establishes it.
2. Use a local SWE model to reason over the IR and relevant repository context for harder questions.
3. When local reasoning returns **UNABLE**, a local Judge model can decide whether more evidence or hosted help is warranted.
4. Escalate to a hosted model with its tools when local capability is insufficient.

The funnel keeps routine, answerable queries on the quick local path. Model reasoning does not write facts into the graph; hosted conclusions remain distinct from facts admitted by the prescribed analysis pipeline.

## Local adaptation

The longer-term direction is to make the local inference stack fit each developer’s hardware, repositories, and recurring work. An example of a proposed three-role stack is a **Guardian**, an **SWE model**, and a **Judge**. Cerberus may automate hardware-specific optimization such as ONNX fusions and optionally derive smaller student models from base models. Specialization should be tunable to the developer’s trade-offs among memory, latency, capability, and context length. The target is a capable three-role local inference stack that can run on ordinary developer hardware without requiring cloud resources. Any of the three roles may instead be deferred to a hosted endpoint. Optionally, any of the three models can be deferred to a hosted endpoint. English-focused engineering models are the default direction; the goal is to spend local compute on the work the developer actually does.

These model-adaptation and escalation capabilities describe the intended direction, not a claim that the full stack is implemented today.

## Starting scope: Python

Python is the first language target. Its dynamic features and loose typing make symbol and type relationships difficult to establish statically, making it a useful proving ground for the evidence rules. The initial focus is to combine the available SCIP, syntax, and language-server evidence carefully, and leave unsupported or ambiguous claims unresolved.

The current repository contains a compiler-backed Python code graph and experiments with graph-based retrieval. The [graph pipeline notes](docs/research/graph-pipeline.myst.md) describe its producers, build order, measured behavior, and known limits. The [Python SCIP toolchain recommendation](docs/research/python-scip-toolchain.myst.md) records why Pyrefly is the selected SCIP producer and what that evidence does and does not establish.

## Research and benchmark infrastructure

`bench/` contains the reusable Cerberus benchmark package for evaluating codebase-intelligence approaches. It includes corpus and source handling, chunking, ranking, retrieval and generation evaluation, metrics, providers, caching, reporting, provenance, and a linear run pipeline. It remains the experimental substrate for measuring approaches and refining the project’s direction.

The project makes room for original ideas and methods drawn from published work. The working principles are:

- Keep established facts distinct from model inference.
- Preserve unresolved cases rather than guessing.
- Make derived repository state reproducible and rebuildable.
- Use experiments to refine the design without treating every early direction as a fixed specification.

## Repository map

- `bench/` — benchmark package, retrieval experiments, and evaluations.
- `reflex/` — closed-loop code graph enrichment, RelateDB/Neo4j snapshots, and graph query service.
- `api/` — API and retrieval components.
- `inference/` — inference service client and benchmarking tools.
- `training/` — model training and evaluation harness (starting with the Guardian tool-authorization model).
- `reflex-web/` — WebGL/React Reflex code-graph viewer with Workbox snapshot caching and IDE loopback integration.
- `cerberus-ide/` — IDE extension host integrating Reflex snapshots, active notebook cell capture, and loopback navigation.
- `codium-shell/` — custom VSCodium desktop build and Cerberus rebranding automation (`.vscodium/`).
- `ide-extensions/` — forked Python/PET extension build and gitignored private `.vsix` staging (`.extensions/`).
- `docs/ADR/` — architectural and research decisions.
- `docs/index.myst.md` — generated documentation site map (`docs/llms*.txt` retired from Git commits).

## Development

Moonrepo provides the repository task graph and affected-based CI selection. The configured projects in `.moon/workspace.yml` are the repository root, `docs/`, `bench/`, `reflex/`, `inference/`, `training/`, `reflex-web/`, `cerberus-ide/`, `codium-shell/`, and `ide-extensions/`. (`api/` is not currently a moon project; Python subprojects run in their own `uv` environments.)

- `npm ci` installs the pinned Moon CLI and MyST toolchain; add `node_modules/.bin` to `PATH` or use a globally installed `moon`.
- `moon run bench:tests`, `moon run reflex:tests`, `moon run training:tests`, `moon run reflex-web:tests`, and `moon run cerberus-ide:tests` run each subproject's suite (and `codium-shell:tests` / `ide-extensions:tests` cover the desktop shell and extension tooling).
- `moon run cerberus-ide:dev` compiles and packs extensions, syncs private `.extensions/private/*.vsix`, starts `reflex-web`, and launches `Cerberus.exe`; `moon run cerberus-ide:launch` boots immediately without rebuilding extensions.
- `moon run root:tests` runs `bench:tests`, `reflex:tests`, `training:tests`, `cerberus-ide:tests`, and `reflex-web:tests`.
- `moon run root:local-checks` adds documentation contracts to those tests.
- `moon run root:docs` runs documentation checks.
- `moon run docs:generate-llms` regenerates `docs/index.myst.md` after source changes (use `-- --with-llms` locally for gitignored `llms*.txt`).

`tests/` contains repository-authored tests. See [tests/pytest.ini](tests/pytest.ini) for suite configuration and [docs/agent-workflow.myst.md](docs/workflow/agent-workflow.myst.md) for the agent workflow.

### VS Code

Open `cerberus.code-workspace` for a multi-root workspace that configures each project with its own Python interpreter (`.venv`) and debugging configurations.

The workspace enables Microsoft's Python Environments extension (`ms-python.vscode-python-envs`, setting `python.useEnvironmentsExtension: true`). Each project has its own `.vscode/settings.json` with `python.defaultInterpreterPath` pointing at its `.venv`, so Test Explorer discovers each project with its own interpreter:

- `api/.vscode/settings.json` — `../tests` (the API test suite lives at the repo root `tests/`)
- `bench/.vscode/settings.json` — `bench/tests` via `pyproject.toml` `testpaths`
- `inference/.vscode/settings.json` — `inference/tests`
- `training/.vscode/settings.json` — `training/tests` via `pyproject.toml` `testpaths`

Do not set a global `python.testing.pytestArgs` at the workspace root; that makes one interpreter collect every project and breaks imports (e.g. `neo4j`, `inference`). The root folder disables pytest discovery; `scripts/` and root tooling are designed to work with any Python 3 and can use the global interpreter.

Individual folder opening is also supported - each subfolder has its own `pyproject.toml` and will use its own `.venv` automatically.

### Devin

Devin reads each subproject's `pyproject.toml` independently. The `deepwiki` MCP server is configured in `.opencode/opencode.json` and works on public repos. For org-level Devin MCP tools (`generate_wiki`, `list_wiki_repos`), use `scripts/devin-mcp-call.ps1` with your `DEVIN_API_KEY`.

## Status

Cerberus is an evolving research workstream and proof-of-concept, not a finished product or a finalized architecture. Its direction is to build a strict, rebuildable repository IR first, then adapt local intelligence around the developer and escalate deliberately when local evidence or capability runs out. The ambition is broad; the first proving ground is Python.

For the human contribution checklist, see [Human workflow](docs/workflow/human-workflow.myst.md).

## Commit messages

Use Conventional Commits: `<type>(<scope>): <summary>`. The type communicates intent; the optional scope names the affected subsystem. Use `feat`/`fix` for feature and bug work, and `docs`, `test`, `build`, `ci`, `refactor`, `perf`, or `chore` when those better describe the change. Mark breaking changes with `!` or a `BREAKING CHANGE:` footer.

Examples:

```text
feat(bench): report retrieval cost
docs(agents): describe commit metadata
ci(azure): validate pull-request commits
```

Azure Build Validation and GitHub Actions validate commits in each PR range. Git-generated merge messages beginning with `Merge` are allowed. Azure DevOps (`origin`) is authoritative; GitHub (`personal`) is a read-only mirror.
