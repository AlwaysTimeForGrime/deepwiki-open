# AGENTS.md

<!--toc:start-->
- [AGENTS.md](AGENTS.md)
  - [Available Repository & System Tools](#available-repository-system-tools)
    - [Agent Execution Rules](#agent-execution-rules)
    - [Commit Metadata for Reporting](#commit-metadata-for-reporting)
  - [bench/AGENTS.md](bench/AGENTS.md)
  - [docs/AGENTS.md](docs/AGENTS.md)
  - [inference/AGENTS.md](inference/AGENTS.md)
<!--toc:end-->

deepwiki-open repository is one bounded workstream in a much larger agentic-engineering research compendium, not a mere deepwiki-clone.
Its focus is code-aware repository intelligence for agentic engineering, informed by Microsoft's Multi-Agent Reference Architecture;
other research areas should use separate repos/projects. I want room for original ideas as well as paper-derived methods,
without rigid process constraining exploration.

This AGENTS.md is a router for top-level AGENTS.md files in `bench/`, `docs/`
and `inference/`; their own routers link to more specific guidance for
progressive disclosure. The TOC table above lists those top-level routers.

## Repository hosting

Azure DevOps (`origin`) is the authoritative repository host. GitHub (`personal`)
is a read-only mirror. Create pull requests, merge changes, and perform other
repository writes through Azure DevOps only; never push branches or open or
merge pull requests on GitHub.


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
  - `api.venv` — core `deepwiki-open` API/retrieval environment (300+ packages)
  - `bench.venv` — `deepwiki-bench` evaluation environment (200+ packages)

- **Codemap MCP:** Use its repository-intelligence tools when they help with a task; they are optional navigation aids, not required startup steps. See [the agent workflow](docs/agent-workflow.myst.md#1-orient-before-editing) for when to use them and how to verify their results.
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
- See [the agent workflow](docs/agent-workflow.myst.md) for the end-to-end agent checklist.

<!-- OPENWIKI:START -->

## OpenWiki

This repository has a generated `openwiki/` evidence index. It is optional just-in-time context, not required startup reading.

- Do not enumerate, preload, or search wikis at task start. Use retrieval when the user asks for it, when unfamiliar architecture or dependency behavior materially affects the task, or when source inspection leaves an important uncertainty. Stop once the question is grounded.
- When those conditions apply and OpenWiki retrieval tools are available, use `openwiki_search` for just-in-time context and `openwiki_read` for the relevant complete sections. If search returns `workspace_required`, ask which listed workspace to use and retry with its ID.
- Use `openwiki_list_workspaces` or `openwiki_list_wikis` when workspace membership itself needs to be discovered.
- If the retrieval tools are unavailable, read `openwiki/quickstart.md` and follow its links to the relevant pages.
- Treat source code and tests as authoritative. A brief's unknowns and review items are verification gaps, not automatic requirements.
- Prefer the narrowest quiet validation that proves the changed behavior. Preserve complete failure output.

Use the repository's documented maintenance process to refresh generated pages after source changes. Check its configuration and completed runs before relying on automatic updates. Do not hand-edit generated OpenWiki pages unless explicitly asked; prefer updating source code/docs and letting OpenWiki regenerate.

<!-- OPENWIKI:END -->
