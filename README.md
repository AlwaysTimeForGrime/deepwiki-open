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

## Bench

`bench/` contains the reusable `deepwiki-bench` package for evaluating codebase-intelligence approaches. It includes corpus and source handling, chunking, ranking, retrieval and generation evaluation, metrics, providers, caching, reporting, workflow execution, and result management.

The bench is also the repository's experimental substrate: research questions can be expressed as campaigns and controlled comparisons rather than being reduced to a single product score.

See `docs/ADR/0001-bench-results-hierarchy.myst.md` for the result/provenance model.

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

## Documentation layout

- `AGENTS.md` — repository-level agent router and scope.
- `docs/AGENTS.md` — router for documentation areas.
- `docs/ADR/` — accepted architectural and research decisions.
- `docs/bench-results/` — durable, progressively navigable benchmark results.
- `docs/archive/` — historical research, plans, and handoffs.
- `docs/llms.txt` — generated short documentation index.
- `docs/llms-full.txt` — generated full documentation corpus for external ingestion.

## Status

This is a research repository, not a finished DeepWiki clone or a fixed product specification. Its current purpose is to provide a bounded place to investigate code-aware repository intelligence and SWE-style agent engineering problems while retaining enough structure to make experiments, failures, and architectural decisions inspectable later.

Ideas are allowed to remain uncertain. Evidence should not pretend to be.
## Commit messages

This repository uses Commitizen with conventional commits. The `commit-msg` hook validates direct `git commit` messages against the same schema. Git-generated merge messages beginning with `Merge` are allowed.

On Windows, use the helper script to compose commits interactively:

```powershell
pwsh.exe -File .\scripts\cz.ps1 commit
```

To enable direct-commit validation, install the tools and hook once per clone:

```powershell
uv tool install commitizen
uv tool install pre-commit
pre-commit install --hook-type commit-msg
```

The hook runs `cz check`; the underlying CLI is provided by the `uv tool` installation (`cz` / `git-cz`).
