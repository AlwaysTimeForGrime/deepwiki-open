# Handoff: Python SCIP tool investigation

Date: 2026-12-09

## Context and goal

Investigate whether Python SCIP indexing can complement Zoekt, ast-grep,
Codemap, and RepoWise on this repository. The intended research question is
whether their distinct evidence types improve source-grounded repository
investigations, not whether any one tool is universally best. Source and tests
remain authoritative; references are not automatically call edges.

The existing comparison harness is `bench/deepwiki_bench/tool_experiment.py`.
It currently compares four tools in nine arms, caches each tool/query/revision
result within a run, and reports provenance and cache counts. Its checked-in
`bench/data/tool-experiment/codex-rs.json` targets Rust, and its ast-grep
adapter explicitly selects Rust. A Python comparison needs its own reviewed
questions and language-aware adapters. The earlier Codex corpus experiment was
cancelled; no completed corpus report was inspected. Preserve its read-only
corpus constraint, check the latest artifacts and checkout before any future
run, and do not initialize a RepoWise index without authorization.

## Installed tools and local fix

- Pyrefly `1.5.3` is installed with `uv tool`; its experimental
  `pyrefly check --report-scip` capability is present.
- `C:\bin\scip.exe` reports `v0.10.0-dev`. It can print and inspect SCIP
  indexes, but `scip stats` failed to count lines on Windows because it treated
  the file URI as a `/C:/...` path. Do not interpret its zero line count as
  the source size.
- `scip-search`, a candidate direct SCIP symbol/reference consumer, was not
  found on `PATH`; native Windows availability and compatibility with these
  Pyrefly indexes have not been verified.
- The npm `@sourcegraph/scip-python` package initially crashed on Windows before
  argument processing because it constructed a regular expression directly
  from `path.sep` (`\`). Passing an explicit JSON environment alone could not
  bypass the startup failure.
- A locally patched checkout is at `C:\Projects\scip-python-winfix`. Its
  `packages/pyright-scip/src/virtualenv/PythonEnvironment.ts` normalizes both
  slash styles; `PythonEnvironment.test.ts` adds regression coverage. The
  patched package was installed globally from that checkout; the global command
  reports `0.6.8`. Nothing was pushed upstream.
- In the patched checkout, the focused Jest run of
  `src/virtualenv/PythonEnvironment.test.ts` and `src/MainCommand.test.ts`
  passed two suites / nine tests, and `npm run build` passed. Root `npm ci`
  failed during bootstrap under Node `v26.13.0`; installing dependencies locally
  in `packages/pyright-scip` and `packages/pyright-internal` enabled the build.
- A global-command smoke test using Windows-style paths and an explicit JSON
  environment produced an index containing `sample.py` and `greet`. An earlier
  forward-slash-path fixture run emitted no documents; use Windows-style paths
  until that behavior is understood.

## Existing indexes

The root `index.scip` and `api/index.scip` were readable when inspected. Both
metadata blocks identify `scip-pyrefly 1.5.3`; the root index reported 217
documents and the API index 50. These are untracked artifacts, and their
freshness and completeness were not established. The worktree had modified and
untracked files, so the Git commit alone is insufficient to establish an index
matches the current source. Preserve existing worktree changes.

## Focused evaluation

A temporary, deliberately incomplete Python fixture used source-exact excerpts
from `api/rag/pipeline.py`, the original `api/rag/__init__.py`, and the full
`api/routers/repo.py`, preserving original source line numbers. No repository
files were changed. The fixture lacks dependencies and most of the pipeline;
these findings do not establish whole-repository coverage.

Both patched `scip-python` and Pyrefly SCIP output identified the same symbol at:

- `api/rag/pipeline.py:175`: `repo_index_exist` definition;
- `api/rag/__init__.py:1`: re-export;
- `api/routers/repo.py:8`: import;
- `api/routers/repo.py:27` and `:78`: uses, which source inspection shows are
  calls.

Both identified the `get_repo_db` definition at `api/rag/pipeline.py:168` and
its reference at `:176`. Pyrefly's native `find-references` returned the five
`repo_index_exist` locations. Its native call hierarchy identified the two
incoming callers but did not show the nested `get_repo_db` outgoing call, despite
that reference appearing in SCIP.

A significant discrepancy needs a controlled follow-up: at
`api/rag/pipeline.py:176`, `scip-python` resolved the `os.path.exists` token to
`ntpath.join`; Pyrefly resolved it to `genericpath.exists`. The environments
were not controlled: `scip-python` recorded Python 3.11 standard-library
symbols and Pyrefly used 3.15. Do not generalize this single finding to a
whole-repository accuracy ranking.

The service import in the shared fixture was unresolved because its source was
absent. In a separate expanded fixture including `api/services/research.py`,
`scip-python` resolved the router import and use to the service's
`prepare_repo_index` definition at line 37. Pyrefly exited with seven
missing-context diagnostics on the shared fixture but still wrote its index.

One `scip-python` run using automatic environment discovery took 60.079 seconds,
about 57 seconds gathering environment information. A separate run of the same
fixture with an explicit empty `--environment` JSON list took 1.830 seconds and
preserved the checked occurrences. These are single observations, not a
benchmark: an empty environment omits dependencies, and the runs are not
semantically equivalent. No comparable clean Pyrefly indexing time was captured.

## Recommendation and next steps

Use Pyrefly as the current baseline and keep patched `scip-python` as an
experimental comparison, not as a validated replacement. For a meaningful
Python pilot:

1. Review a small, revision-pinned set of definitions, references, non-call
   uses, aliases, and caller investigations independently from either index.
2. Match the Python version, dependency metadata, project roots, and source
   snapshot for both indexers. Investigate `os.path.exists` and the
   forward-slash-path behavior explicitly.
3. Test a direct SCIP consumer such as `scip-search` on Windows before choosing
   it; the official `scip` CLI's inspection commands are not themselves a
   symbol-reference query interface.
4. Compare each tool alone, the existing four-tool baseline, and the baseline
   plus SCIP. Record index creation time and size separately from query
   latency, errors, unavailable tools, source revision, dirty state, versions,
   index digest, and cache hits. Reused cache results are not independent
   timing samples.
5. If a shared evidence layer is warranted, preserve native output and
   provenance. Keep symbol references, source-verified call expressions,
   file dependencies, and model-generated explanations as distinct evidence
   kinds; do not treat unknown freshness as current or agreement as proof.

Temporary evaluation artifacts were retained under
`C:\Users\ubuntu\AppData\Local\Temp\tmp.XR8BfebFcd` and
`C:\Users\ubuntu\AppData\Local\Temp\scip-eval-3atg_ktb`; they are not
reliable durable storage. No full-corpus experiment was run in this session.
