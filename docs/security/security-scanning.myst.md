---
title: "Security scanning: Betterleaks, Syft, Grype, Trivy, and OSV"
description: "Local secret, SBOM, dependency, filesystem, and configuration scanning for the repository."
keywords:
  - security
  - betterleaks
  - syft
  - grype
  - trivy
  - osv
---
(security-scanning)=

# Security scanning

The repository has two security layers: a fast secret scan in the pre-commit
gate, and an on-demand SBOM/vulnerability scan that runs all five tools.

## Tool roles

| Tool | Role |
| --- | --- |
| **Betterleaks** | Staged-change secret scanning in `prek`; full tree scan in the security task. Drop-in Gitleaks successor. |
| **Syft** | Generates a CycloneDX SBOM from the working tree. |
| **Grype** | Scans the Syft SBOM for known vulnerabilities. |
| **Trivy** | Scans the filesystem for vulnerabilities, secrets, and misconfigurations. |
| **OSV-Scanner** | Scans lockfiles and manifests against the OSV database. |

Grype, Trivy, and OSV overlap by design. The combined counts are a raw
indicator, not a deduplicated vulnerability count. Triage from the individual
reports.

## Versions

Tested with:

- Betterleaks `1.10.1`
- Syft `1.57.2`
- Grype `0.122.1`
- Trivy `0.77.0`
- OSV-Scanner `2.7.1`

Install on Windows with WinGet:

```powershell
winget install --id Betterleaks.Betterleaks -e
winget install --id Anchore.Syft -e
winget install --id Anchore.Grype -e
winget install --id AquaSecurity.Trivy -e
winget install --id Google.OSVScanner -e
```

## Pre-commit secret scanning

`prek` runs Betterleaks on staged changes. It does not scan the full tree or
history; `prek run --all-files` still only scans the staged diff. For a full
tree scan, use the security task or run:

```powershell
betterleaks dir . --report-format json --report-path .security/security/betterleaks.json --redact --no-banner
```

## Full security scan

```powershell
# Default: fail on high or critical findings
moon run root:security

# Report everything without failing the gate
moon run root:security-baseline

# Direct invocation with options
python scripts/security_scan.py --fail-on none
python scripts/security_scan.py --skip trivy --fail-on critical
python scripts/security_scan.py --offline
```

Output is written to `.security/security/` and is ignored by Git:

```text
.security/security/
  sbom.cdx.json
  betterleaks.json
  grype.json
  trivy.json
  osv.json
  summary.json
  logs/
```

`summary.json` contains per-tool versions, durations, status, severity counts,
and sample findings. The individual JSON reports contain the full results.

## Gate semantics

- Default `--fail-on high`: exit `1` when any tool reports a high or critical
  finding.
- `--fail-on none` records findings but exits `0`.
- Exit `2` means a tool was missing, timed out, or produced an invalid report.
- Unknown severities are reported but do not fail the gate.

The gate is intentionally not part of `prek`: the scanners are slower, need
vulnerability databases, and would make every commit expensive.

## Offline behavior

- Betterleaks and Syft do not need the network for a local tree scan.
- Grype uses its locally cached vulnerability database.
- Trivy uses `--skip-db-update` with `--offline`.
- OSV-Scanner uses `--offline-vulnerabilities`.

`--offline` assumes the databases are already cached. It does not populate
them. Run once with network access, or provision the caches on the CI agent,
before relying on offline mode.

## GitHub Actions workflows

- `actionlint` runs in the pre-commit gate for `.github/workflows/*.yml`.
- `pinact` runs in the pre-commit gate and rejects any workflow action that is
  not pinned to a full 40-character commit SHA. Refresh pins deliberately with
  `pinact run -u`, which also moves actions to their latest majors.
- `zizmor` is a manual security audit:

  ```powershell
  prek run zizmor --stage manual --all-files
  ```

  The current baseline has no high-severity findings; four medium findings
  remain, covering credential persistence and overly broad permissions. It is
  intentionally not a blocking pre-commit hook yet.

## Source spellcheck (typos)

`typos` runs in `prek` and `moon run root:typos`. The `_typos.toml` config
excludes generated and local-only trees (`docs/CHANGELOG.myst.md`,
`.vscodium/**`, `.extensions/**`, `training/*.jsonl`, and `openwiki/**`) and accepts the code tokens `ba` and `unparseable`.

## Dependency hygiene (Deptry)

Deptry is gated for missing, undeclared, and dev-only runtime imports in both
Python projects. The configuration lives in each `pyproject.toml`:

- `api`: `[tool.deptry]` with `known_first_party = ["api"]`, module maps for
  `git`, `google`, and `dotenv`, and the `dev` group marked as development.
- `bench`: first-party modules `bench`, `cerberus_bench`, and
  `cerberus_bench_cli`, the `test` group marked as development, and nested
  `tests/` excluded from import scanning.

Run it with:

```powershell
moon run root:deptry
python scripts/deptry_check.py
```

`prek` also runs it on every commit. `DEP002` (unused dependency) is currently
ignored so this gate focuses on missing or misclassified dependencies. Remove
that ignore temporarily when auditing unused dependencies.

## Manual audit tasks

These are intentionally not part of `local-checks`. Run them when reviewing a
change or before a mirror push:

| Task | Purpose |
| --- | --- |
| `moon run root:audit-git-sizer` | History size and blob audit. |
| `moon run root:audit-vulture` | Dead-code audit; current baseline has known false positives. |
| `moon run root:audit-zizmor` | Workflow security audit; current baseline has high-severity findings. |
| `moon run root:audit-rumdl` | Markdown lint on active docs with MyST-hostile rules disabled. |
| `moon run root:audit-yamllint` | Relaxed YAML style check. |

## Evaluated but not gated

| Tool | Verdict |
| --- | --- |
| **Vulture** | Manual dead-code audit. It found one real unreachable line (now fixed); the remaining hits are type-checking string annotations and unused API parameters. Not a gate. |
| **Taplo** | `taplo lint` passes. `taplo fmt --check` wants to reformat three TOML files; TOML syntax is already covered by `check-toml`. Formatting is not gated. |
| **Biome** | No JavaScript/TypeScript files in this repo. Not wired. |
| **Hadolint** | No Dockerfiles in this repo. Not wired. |
| **Rumdl** | 1,434 default Markdown findings, mostly line length/frontmatter rules that conflict with MyST. Not gated without a dedicated rule set. |
| **Lychee** | Not installed in this environment; the MyST build already runs `--check-links` for documentation links. |
| **Yamllint** | 39 style findings (line length, document-start, truthy). Actionlint and `check-yaml` already cover workflow correctness. Not gated. |
| **Shellcheck** | No `.sh` files. Actionlint runs shellcheck on workflow `run:` blocks when it is installed. |
| **shfmt** | No shell scripts, and the binary is not installed. Not applicable. |
| **git-sizer** | One-time history audit: max blob 2.1 MB, 64 MB unique blob data, history depth 504. Healthy; not a gate. |

Biome and Hadolint are worth revisiting if the frontend or container build
files land here.
