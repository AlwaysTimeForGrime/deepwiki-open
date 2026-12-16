---
title: "Commit-keyed CodeQL on the GitHub mirror"
description: "Run CodeQL on the public GitHub mirror for a specific commit and cache the SARIF findings locally."
keywords:
  - codeql
  - github
  - security
  - mirror
  - sarif
---
(codeql-commit-scan)=

# Commit-keyed CodeQL on the GitHub mirror

The on-premises repository does not have GitHub Advanced Security. CodeQL runs
on the public GitHub mirror instead, using GitHub-hosted runners, and the
results are copied back as SARIF for local inspection. No CodeQL database is
built on the workstation.

## How it works

1. `scripts/codeql_commit.py` verifies the commit exists in the mirror.
2. It dispatches `.github/workflows/codeql-commit.yml` on the mirror's default
   branch with the requested SHA.
3. GitHub Actions checks out that exact commit and runs CodeQL for Python and
   JavaScript/TypeScript.
4. The workflow uploads `codeql-results` as a `codeql-sarif-<sha>` artifact.
5. The helper downloads the artifact, normalizes the SARIF, and writes a
   commit-keyed summary under `.security/codeql/<sha>/`.

The workflow uses `upload: never`; it does not create GitHub code-scanning
alerts for historical commits. The cached SARIF is the result.

## Prerequisites

- The GitHub CLI is installed and authenticated: `gh auth status`.
- The mirror is public and its default branch contains
  `.github/workflows/codeql-commit.yml`.
- The requested commit exists in the mirror. A stale mirror returns an error
  instead of scanning the wrong code.

## Usage

```powershell
# Current HEAD, resolved against the mirror
python scripts/codeql_commit.py

# A specific mirrored commit
python scripts/codeql_commit.py --sha <40-character-sha>

# Machine-readable output
python scripts/codeql_commit.py --sha <sha> --json

# Re-run even when a cached summary exists
python scripts/codeql_commit.py --sha <sha> --force
```

The first run dispatches the workflow and waits for it to finish. Later runs
for the same SHA read the cache and return immediately.

## Cache layout

```text
.security/codeql/<sha>/
  raw/
    python.sarif
    javascript.sarif
  summary.json
```

`.security/` is ignored by Git. The summary contains the run URL, result
counts by severity and rule, and one entry per finding with path and line.

## Options

| Option | Default | Purpose |
| --- | --- | --- |
| `--repo` | `AlwaysTimeForGrime/deepwiki-open` | Mirror repository |
| `--sha` | current `git HEAD` | Commit to analyze |
| `--ref` | `main` | Mirror default branch |
| `--workflow` | `codeql-commit.yml` | Workflow file to dispatch |
| `--cache-dir` | `.security/codeql` | Summary and SARIF cache |
| `--timeout` | `1800` | Seconds to wait for CodeQL |
| `--force` | off | Ignore an existing cached result |
| `--json` | off | Print the summary as JSON |

## Workflow requirements

`workflow_dispatch` only works when the workflow exists on the default branch.
A workflow added only to a feature branch cannot be dispatched. Keep
`.github/workflows/codeql-commit.yml` in the ADO source so mirror updates carry
it, or add it directly to the mirror's default branch.

## Notes

- CodeQL analyses are tied to the commit being checked out, not to an ADO pull
  request. This is post-commit posture, not a merge gate.
- The SARIF artifact is retained for seven days; the local cache is the durable
  copy.
- The helper uses `gh` and requires no separate GitHub token in the repository.
- These findings are GitHub CodeQL results, not Azure DevOps Advanced Security
  alerts. The `advsec_*` MCP tools remain cloud-only.
