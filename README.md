# deepwiki-open

`deepwiki-open` is an experimental workstream for **code-aware repository intelligence and SWE-agent engineering research**.

The name is deliberately broader than a product specification. The project is a place to investigate how software-engineering agents can reason about real repositories, how those claims can be evaluated, and how recurring agent failure modes can be reduced to reproducible engineering constraints.

## What this repository is for

The repository combines three related concerns:

1. **Repository intelligence**
   - indexing, retrieval, ranking, and evaluation over source repositories;
   - experiments with code-aware context and agent-facing information;
   - reusable benchmarking infrastructure for comparing approaches.

2. **SWE-agent reliability research**
   - identify concrete engineering failure modes;
   - turn useful observations into falsifiable hypotheses;
   - prefer mechanically reproducible evidence over self-reported agent success;
   - develop deterministic repository guards when a failure mode admits one.

3. **Research infrastructure**
   - preserve experiment provenance and results;
   - keep generated and agent-facing documentation reproducible;
   - record architectural decisions explicitly;
   - separate exploratory research from repository policy.

The goal is not to force every research question into a predetermined architecture. The repository should remain capable of accommodating both original ideas and methods derived from published work.

## Research philosophy

A recurring pattern in this repository is:

```text
engineering concern
        ↓
falsifiable hypothesis
        ↓
executable experiment
        ↓
measured evidence
        ↓
counterexample / refinement
        ↓
deterministic invariant, when justified
```

LLMs and agents may help generate hypotheses, explore implementations, or interpret results. **Repository enforcement is different:** when a rule becomes a guard, its pass/fail condition should be concrete and reproducible rather than dependent on an LLM deciding that the work "looks correct."

This distinction is intentional. Probabilistic reasoning is useful for discovery; deterministic checks are preferred for enforcement.

See [Agentic engineering loop](docs/agentic-engineering-loop.myst.md) for how the repository translates that pattern into contracts, evidence, and tooling.

## Bench

`bench/` contains the reusable `deepwiki-bench` package for evaluating codebase-intelligence approaches. It includes corpus and source handling, chunking, ranking, retrieval and generation evaluation, metrics, providers, caching, reporting, provenance, and a linear run pipeline.

The bench is also the repository's experimental substrate: research questions can be expressed as campaigns and controlled comparisons rather than being reduced to a single product score.

See `docs/ADR/0005-benchmark-output-contract.myst.md` for the output and provenance contract, and `deepwiki-bench run --help` for the current interface.

## Repository guards

Repository guards exist to catch mechanically observable failures before they become trusted evidence or agent context.

Current documentation-hygiene work includes:

- deterministic generated documentation;
- one source enumeration per generated corpus;
- bidirectional index/link checks;
- generated-file freshness checks;
- explicit `AGENTS.md` size and root-to-leaf context-chain limits;
- matching local and CI enforcement;
- deterministic enforcement predicates rather than LLM-as-judge policy checks.

See `docs/ADR/0002-documentation-hygiene.myst.md` for the specification.

## Moonrepo tasks

Moonrepo provides the repository task graph and affected-based CI selection. The configured projects are the repository root, `docs/`, `api/`, and `bench/`; the Python suites run in their own `uv` environments.

- `npm ci` installs the pinned Moon CLI and MyST toolchain; add `node_modules/.bin`
  to `PATH` or use a globally installed `moon`.
- `moon run api:test-unit` runs the offline API/repository unit slice.
- `moon run bench:test-unit` runs the benchmark package unit tests.
- `moon run root:tests` runs both suites in their intended Python environments.
- `moon run root:local-checks` adds the documentation contracts to those tests.
- `moon run root:docs` runs only documentation checks.
- `moon run docs:generate-llms` regenerates documentation indexes after source changes.
- `moon ci :test :lint` is the current pipeline invocation; it currently selects no tasks. Fixing that target-name selection is deferred.

Test tasks (`test-unit`) use smart caching (`cacheLifetime: '7 days'`), so changing only docs skips the test suite. Non-test tasks run locally only: `typos` and `deptry` are `runInCI: skip`; `security` and `audit-*` are `runInCI: false`.

`tests/` holds the tests authored in this repository (API/RAG and repository tooling); upstream deepwiki-open tests are not vendored. See `tests/pytest.ini` for the suite configuration.

## Git hooks

Git hooks are registered as Git config entries (Git >= 2.54); no `.git/hooks` shims are written.

- `moon run root:install-hooks` — one-time per clone; checks required tools and registers `prek` for `pre-commit`/`commit-msg` and `moon` for `pre-push`.
- `moon run root:hooks-status` — read-only check; exits 1 if a managed hook is missing, misconfigured, or disabled, and prints the repair command.
- `git hook list --show-scope pre-commit` (or `commit-msg`, `pre-push`) — inspect what Git will run.
- `git config --local hook.moon-pre-push.enabled false` — disable one tool without touching the other.
- `git config --local extensions.worktreeConfig true`, then `git config --worktree hook.moon-pre-push.enabled false` — per-worktree override.

## Azure DevOps MCP

The OMP and OpenCode project configs (`.omp/mcp.json`, `.opencode/opencode.json`) register the full on-premises Azure DevOps MCP server for repository sessions. `npm ci` installs its pinned package. See the [integration guide](docs/azure-devops-mcp.myst.md) for credential setup, TLS trust, tools, and write boundaries. It is not a CI dependency.

## Documentation layout

- `AGENTS.md` — repository-level agent router and scope.
- `docs/AGENTS.md` — router for documentation areas.
- `docs/ADR/` — accepted architectural and research decisions.
- `docs/archive/` — historical research, plans, and handoffs.
- `docs/llms.txt` — generated short documentation index.
- `docs/llms-full.txt` — generated full documentation corpus for external ingestion.
- `openwiki/` — generated, claim-backed code wiki for optional repository navigation; an adjunct to authored docs, excluded from the MyST site and LLM corpus.
- `docs/openwiki-workflow.myst.md` — regeneration guidance for the adjunct OpenWiki code wiki and its ADO migration boundary.

## Status

This is a research repository, not a finished DeepWiki clone or a fixed product specification. Its current purpose is to provide a bounded place to investigate code-aware repository intelligence and SWE-style agent engineering problems while retaining enough structure to make experiments, failures, and architectural decisions inspectable later.

Ideas are allowed to remain uncertain. Evidence should not pretend to be.

For the human contribution checklist, see [Human workflow](docs/human-workflow.myst.md).

## Commit messages

Use Conventional Commits: `<type>(<scope>): <summary>`. The type communicates intent; the optional scope names the affected subsystem, not the author or agent. Scopes are open vocabulary, not a fixed allowlist. Use `feat`/`fix` for feature and bug work; use `docs`, `test`, `build`, `ci`, `refactor`, `perf`, or `chore` when those better describe the change. Mark breaking changes with `!` or a `BREAKING CHANGE:` footer.

Examples:

```text
feat(bench): report retrieval cost
docs(agents): describe commit metadata
ci(azure): validate pull-request commits
```

Commit types and scopes make agent changes machine-readable; git-cliff turns release-relevant Conventional Commits into categorized changelog notes.

Azure Build Validation and GitHub Actions validate all commits in each PR range. Git-generated merge messages beginning with `Merge` are allowed.

For interactive human use on Windows:

```powershell
pwsh.exe -File .\scripts\cz.ps1 commit
```

For agents and other non-interactive callers, pass the conventional subject directly:

```powershell
git commit -m "docs(agents): describe commit metadata"
```

Install the tools and hooks once per clone. On Windows, install git-cliff with WinGet; keep the Commitizen version aligned with CI:

```powershell
winget install git-cliff
uv tool install "commitizen==4.20.1"
uv tool install "prek==0.6.1"
moon run root:install-hooks
prek run --all-files
```

## Changelog and versions

`cz.yaml` is the version source. `cz bump` remains the release mechanism: it selects the version and creates the version commit and tag; it does not update the changelog because `update_changelog_on_bump` is false. Git-cliff generates the MyST changelog from Conventional Commits and available Git tags. To prepare checked-in notes, preview with `pwsh.exe -File .\scripts\cliff.ps1 -OutputPath $env:TEMP\CHANGELOG.myst.md`; when a release is approved, preview the bump with `pwsh.exe -File .\scripts\cz.ps1 bump --dry-run --yes`, run `pwsh.exe -File .\scripts\cz.ps1 bump --yes` on the release branch, then run `pwsh.exe -File .\scripts\cliff.ps1` to generate `docs/CHANGELOG.myst.md`. Review and submit the bump commit and generated notes through the approved PR workflow; push the tag only after the PR merges. The trusted `main` pipeline publishes a separate `git-cliff-changelog` artifact after strict MyST and link validation. It reflects the `main` checkout and tags available to that build, not a release-branch snapshot, and does not replace release-PR checked-in notes. It writes only to artifact staging and never modifies the checked-in changelog, creates commits/tags, or pushes.

Before the first release, create a tag matching the configured `cz.yaml` version on a baseline commit already merged to shared `main`, then publish that baseline tag so release clones can see it. A normal bump requires at least one eligible conventional commit after the matching tag. If `HEAD` is at the baseline, Commitizen returns `[NO_COMMITS_FOUND]` and makes no release; do not use `--allow-no-commit` unless a version-only release is explicitly intended. For later releases, preview and bump on the same release branch, and follow the post-merge tag-push rule above.
