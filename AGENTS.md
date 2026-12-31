# AGENTS.md

<!--toc:start-->
- [AGENTS.md](AGENTS.md)
  - [Available Repository & System Tools](#available-repository-system-tools)
    - [Agent Execution Rules](#agent-execution-rules)
    - [Commit Metadata for Reporting](#commit-metadata-for-reporting)
  - [Cerberus Monorepo](#cerberus-monorepo)
    - [Project Structure](#project-structure)
    - [Why Not a uv Workspace?](#why-not-a-uv-workspace)
    - [Working with Individual Projects](#working-with-individual-projects)
    - [moonrepo](#moonrepo)
  - [bench/AGENTS.md](bench/AGENTS.md)
  - [docs/AGENTS.md](docs/AGENTS.md)
  - [inference/AGENTS.md](inference/AGENTS.md)
<!--toc:end-->

Cerberus is one bounded workstream in a much larger agentic-engineering research compendium, not a mere DeepWiki clone.
Its focus is code-aware repository intelligence for agentic engineering, informed by Microsoft's Multi-Agent Reference Architecture;
other research areas should use separate repos/projects. I want room for original ideas as well as paper-derived methods,
without rigid process constraining exploration.

This AGENTS.md is a router for top-level AGENTS.md files in `bench/`, `docs/`
and `inference/`; their own routers link to more specific guidance for
progressive disclosure. The TOC table above lists those top-level routers.

## Repository hosting

Azure DevOps (`origin`) is the authoritative repository host. GitHub
(`github-mirror`) accepts branch pushes as a writable mirror. Create pull
requests, merge changes, and perform other repository writes through Azure
DevOps; do not open or merge pull requests on GitHub unless explicitly asked.

Attn all agents, the following tools are made available to you when working
in this repository. Make sure you are certain which tools need non-interactive
flags, if needed/available, by using your web tools. If uncertain, an alternative
is calling the tool with a timeout, guaranteeing you will not be locked out.

## Available Repository & System Tools

The following CLI tools are installed in this environment (note: repo-level configs like `Taskfile.yml`, `hk.pkl`, or `tach.toml` may not be initialized yet—check before assuming pre-configured targets):

- **Task & hooks:** `go-task` (`task`), `hk`
- **Commits & architecture:** `commitizen` (`cz`), `tach`
- **Git & worktrees:** `git-branchless`, `worktrunk` (`wt`), and `git-extras` + 50+ Git utilities under `C:\Program Files\Git\mingw64\bin`
- **Structured data:** `jq`, `yq`, `json-grep`
- **Python environments:**
  - `uv` / `uv tool` (system-managed CLIs)
  - `api.venv` — core Cerberus API/retrieval environment (300+ packages)
  - `bench.venv` — benchmark evaluation environment (200+ packages)

- **Codemap MCP:** Use its repository-intelligence tools when they help with a task; they are optional navigation aids, not required startup steps. See [the agent workflow](docs/workflow/agent-workflow.myst.md#1-orient-before-editing) for when to use them and how to verify their results.
- **Codemap task context:** For `prep`/`finalize` dependency snapshots (`_AGENTCTX_<uuid>/`), use `scripts/codemap_ctx.py` per [codemap-task-context](.agents/skills/codemap-task-context/SKILL.md).

### Agent Execution Rules

- **Verify config files first:** Check for `Taskfile.yml`, `hk.pkl`, `tach.toml`, or `.cz.toml` before invoking workflow targets; fall back to direct commands if unconfigured.
- **Target the right venv:** Run API/retrieval commands with `api.venv` and benchmark commands with `bench.venv` (or `uv run` with explicit environment selection) rather than mixing dependencies.
- **Stay non-interactive:** Pass non-interactive flags or write files directly; do not invoke interactive TUI/prompt modes (e.g., `cz commit` without message flags or interactive `tach init`).
- **Protect repo & worktree state:** Treat `git-branchless` and `worktrunk` state-mutating commands as opt-in unless explicitly requested.

### Commit Metadata for Reporting

- Use conventional commit subjects: `type(scope): summary`. The scope describes the changed subsystem, not the author or agent; scopes are open vocabulary, not a fixed list.
- Use `feat` and `fix` for feature and bug work; use `docs`, `test`, `build`, `ci`, `refactor`, `perf`, or `chore` when those better describe the change.
- Mark breaking changes with `!` in the subject or a `BREAKING CHANGE:` footer.
- Commit non-interactively with a conventional subject. PR Build Validation runs `cz check`; do not bypass it with `--no-verify`.
- **Release safety:** `cz bump` changes the version/changelog and creates a Git commit and tag; run it only when explicitly requested and after a release baseline exists.
- See [the agent workflow](docs/workflow/agent-workflow.myst.md) for the end-to-end agent checklist.

## Cerberus Monorepo

Cerberus is a Python monorepo of independent uv projects that share a repository but **cannot share dependencies** due to conflicting package requirements. Each project maintains its own virtual environment and lockfile.

### Project Structure

| Project | Directory | Purpose | Python |
| --------- | ----------- | --------- | -------- |
| `cerberus-api` | `api/` | Backend API - smart code analysis and AI-powered documentation generation | 3.14 |
| `cerberus-bench` | `bench/` | Reusable evaluation bench for codebase intelligence research | 3.14 |
| `reflex` | `reflex/` | Closed-loop code graph enrichment and snapshot retrieval | 3.14 |
| `cerberus-inference` | `inference/` | Client for local inference endpoints (rerank, tokenize) | 3.11 (`<3.12`) |
| `cerberus-training` | `training/` | Model training and evaluation harness (Guardian tool-authorization model and future models) | 3.12 (`<3.13`) |

### Why Not a uv Workspace?

uv workspaces require a single shared `uv.lock` and `.venv`, which means all members must use compatible dependency versions. Since `api/`, `bench/`, `inference/`, and `training/` have **conflicting dependency requirements**, they cannot be combined into a uv workspace. Each project is an independent uv project with its own lockfile and virtual environment.

### Working with Individual Projects

Each subproject is a standalone uv project. Run uv commands with `--project`:

```powershell
# Sync all projects
uv sync --project api
uv sync --project bench
uv sync --project reflex
uv sync --project inference
uv sync --project training

# Run tests in a specific project
uv run --project api -m pytest
uv run --project bench -m pytest
uv run --project reflex -m pytest
uv run --project inference -m pytest
uv run --project training -m pytest

# Add a dependency to a specific project
uv add --project api <package>
```

Or use the VS Code tasks defined in `cerberus.code-workspace`:

- `uv sync api` / `uv sync bench` / `uv sync inference` / `uv sync training`
- `uv sync all` (syncs all four)

### moonrepo

Moonrepo is configured in `.moon/workspace.yml` and tracks all projects: `root`, `docs`, `bench`, `reflex`, `inference`, `training`, `reflex-web`, `cerberus-ide`, `codium-shell`, and `ide-extensions`. (`api/` is not currently a moon project.)

`reflex-web/` and `cerberus-ide/` are the npm/TypeScript exceptions to the uv-project rule: each has its own `package.json`/`package-lock.json` and `moon.yml` (`language: typescript`). `reflex-web`'s tasks wrap its npm scripts — `moon run reflex-web:tests` runs vitest then Playwright (serialized; parallel runs starve the e2e dev-server pair), `moon run reflex-web:dev` for the Vite server, `moon run reflex-web:build` for `tsc -b && vite build`. See `reflex-web/AGENTS.md` and `reflex-web/README.md`. `cerberus-ide` bundles the IDE host extension (`esbuild`) and runs vitest + real Extension Host tests via `@vscode/test-electron` (`moon run cerberus-ide:tests`), with `moon run cerberus-ide:dev` (full extension build/sync + launch) and `moon run cerberus-ide:launch` (fast launch); see `cerberus-ide/AGENTS.md`. `codium-shell/` builds and rebrands `.vscodium` (`Cerberus.exe` + `cerberus-tunnel.exe`), and `ide-extensions/` builds forked Python/PET extensions alongside gitignored `.extensions/private/*.vsix` payloads.

Run moon tasks from the repo root:

```powershell
moon run api:tests
moon run bench:tests
moon run reflex:tests
moon run inference:tests
moon run training:tests
moon run reflex-web:tests
moon run cerberus-ide:tests
moon run root:tests   # runs bench:tests + reflex:tests + training:tests + cerberus-ide:tests + reflex-web:tests
```
