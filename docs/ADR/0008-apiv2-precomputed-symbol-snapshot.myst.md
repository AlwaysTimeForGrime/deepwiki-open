---
title: "apiv2 slice 1: precomputed symbol snapshot"
description: Harvest pyrefly answers for every symbol once, answer "who calls X" from a local artifact.
date: 2026-12-10
label: adr-apiv2-precomputed-symbol-snapshot
---

# apiv2 slice 1: precomputed symbol snapshot

- **Status:** Proposed
- **Decision owner:** deepwiki-open
- **Supersedes:** none
- **Related:** [ADR 0006](0006-apiv2-stateless-pyrefly-adapter.myst.md), [ADR 0007](0007-apiv2-persistent-lsp-session.myst.md)

# apiv2 slice 1: precomputed symbol snapshot

## Context and Problem Statement

`apiv2/` is a clean slate. The first slice answers one question over our own
Python repository: **who calls this symbol?**

For example: if an engineer is about to change `api/repository.py:_extract_repo_name`,
they need to know every place that calls it, so they can evaluate whether the
change breaks anything. The answer must be trustworthy — no confidence scores,
no heuristics, no guesses. Either pyrefly's type checker resolved a reference,
or it did not.

`pyrefly 1.5.3` is installed. It can answer this question in three different
ways. The decision is which one `apiv2` should standardize on.

`pyrefly check --report-scip` produces a SCIP index in about one second on this
repository's `api/` and `bench/` modules. The index records **definitions,
references, hover documentation, and implementation relationships** — the type
checker's own determination of which symbol calls which other symbol. A single
invocation gives us the entire call graph for the whole project.

The alternative query interface, `pyrefly query find-references`, starts a fresh
process for every question. It re-reads and re-parses the entire project each
time, uses about 294 MB of working memory per invocation on `api/`, and shares
no state between calls. It is a tool for IDEs, not for a service that answers
many questions.

## Decision Drivers

* An answer must be provable from source code. No confidence values, no
  heuristics, no guesses.
* Absence must be meaningful: no result means no reference exists, not "we could
  not tell."
* Interactive latency for a single question on this repository.
* Fewest moving parts that still meet the above.
* Clean slate: `apiv2/` imports nothing from `api/`.
* No test files; correctness is demonstrated by running queries and reading
  output against source.

## Considered Options

1. **Stateless CLI oracle** — run `pyrefly query find-references` per question.
   Each invocation starts a fresh process, indexes the project, finds references
   to one symbol, prints JSON, exits.
2. **Persistent LSP session** — start one `pyrefly lsp` process when `apiv2`
   starts. Keep it running. Send `textDocument/references` per question.
3. **Precomputed symbol snapshot** — run `pyrefly check --report-scip` once to
   parse the single `index.scip` and join it against one AST pass, producing a
   snapshot file containing every symbol and every implementation relationship.
   Answer questions by reading the snapshot file directly.

## Decision Outcome

Chosen option: **Precomputed symbol snapshot.**

It is the only option where the expensive work — reading and understanding the
whole project — happens exactly once. After that, answering any question is a
local file read. `apiv2` is designed to answer corpus-wide questions — "which
functions have no callers?", "what touches this module?" — not just one-off
questions. For that workload, per-query startup cost dominates and must be
eliminated.

### Design Invariants

The accepted design is governed by these invariants:

1. **The snapshot records the Git commit and pyrefly version it was built
   with.** A query against a snapshot whose commit does not match `HEAD` fails
   loudly instead of answering from stale data.
2. **Every stored reference is an engine-emitted location** (file path, line,
   column). Nothing is invented or inferred by `apiv2`.
3. **Callable enumeration lists definitions only.** It does not guess
   relationships — it only says "here is a symbol named X at this location."
4. **The module never reads `api/`.** `apiv2` is a clean slate.

## Consequences

### Positive

* Corpus-wide questions become cheap local file reads. Asking "which functions
  have no callers?" is one snapshot read instead of running pyrefly once per
  symbol.
* The build cost is explicit and visible: one `pyrefly check --report-scip`
  run, about one second on this repository's `api/` and `bench/` modules.
* Failure is local and visible. If the snapshot build fails, you know
  immediately instead of getting silently wrong answers.
* The public interface (`apiv2 callers <symbol>`) stays the same regardless of
  which internal approach we use, so this decision is reversible.

### Negative

* The snapshot is stale by construction. The moment you edit a file, the
  snapshot no longer matches the code on disk. The commit guard prevents silent
  wrong answers, but it means you must rebuild after editing.
* A partial build (engine failure partway through) must be detected, or an
  incomplete snapshot looks like "no callers exist." The build verification
  invariant prevents this.

## Confirmation

The decision is confirmed by tests and deterministic CLI checks:

* Build tests verify the snapshot is created with a valid commit hash and
  pyrefly version, that every discovered symbol appears exactly once, and that
  references are engine-emitted locations.
* Query tests verify that asking about a symbol returns the expected references
  from the snapshot, that a stale commit (mismatched with `HEAD`) is rejected
  with a nonzero exit code, and that a partial build (missing symbols) fails
  loudly.
* Comparison tests verify that snapshot results match live `pyrefly query
  call-hierarchy` output on the same repository state for a representative
  sample of symbols.
* The `apiv2 build` command completes in under five seconds on `api/` and
  `bench/`.

## Proposed Solution Outline

### 1. Snapshot build

`apiv2 build` runs `pyrefly check --report-scip` once, parses the SCIP output,
and writes a snapshot file:

```text
apiv2/
  snapshot.json
```

Snapshot format:

```json
{
  "commit": "a1b2c3d4e5f6...",
  "pyrefly_version": "1.5.3",
  "built_at": "2026-12-10T12:00:00Z",
  "symbols": {
    "api.repository._extract_repo_name": {
      "def_site": {
        "file": "api/repository.py",
        "line": 175,
        "column": 9
      },
      "references": [
        {
          "file": "api/repository.py",
          "line": 168,
          "column": 25,
          "kind": "call"
        },
        {
          "file": "api/services/research.py",
          "line": 42,
          "column": 10,
          "kind": "import"
        }
      ]
    }
  }
}
```

### 2. Snapshot query

`apiv2 callers <symbol>` reads `snapshot.json`, verifies that `commit` matches
`git rev-parse HEAD`, and prints the references for the requested symbol. If
the commit does not match, it exits nonzero with a message naming the mismatch.

### 3. Files

* `apiv2/snapshot.py` — open snapshot, verify commit/pyrefly version, query by
  symbol
* `apiv2/harvest.py` — run `pyrefly check --report-scip`, parse SCIP, write
  snapshot
* `apiv2/cli.py` — `apiv2 build` (build snapshot), `apiv2 callers <symbol>`
  (query snapshot)

## Interface Design

This section declares the public interface in Python. It contains **type
declarations only** — dataclasses, protocols, function signatures, and
exception classes. There is **no implementation logic**: no file I/O, no
subprocess calls, no JSON parsing. Implementations satisfy these contracts
but may be replaced without changing this interface.

### Data shapes

```python
# apiv2/types.py — immutable data shapes

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, Sequence, Self


@dataclass(frozen=True)
class SourceLocation:
    """A single position in a source file.

    All line and column numbers are 1-based, matching how editors and
    humans read files. Columns count UTF-16 code units, matching
    pyrefly's output format.
    """
    file: str      # repository-relative POSIX path
    line: int      # 1-based line number
    column: int    # 1-based UTF-16 column


@dataclass(frozen=True)
class SymbolReference:
    """One place where a symbol is referenced.

    ``kind`` describes what kind of reference it is: ``"call"`` means the
    symbol is invoked, ``"import"`` means it is imported,
    ``"definition"`` means it is defined here, and ``"declaration"`` means
    it is declared but not necessarily called.
    """
    location: SourceLocation
    kind: str      # "call" | "import" | "definition" | "declaration"


@dataclass(frozen=True)
class SymbolEntry:
    """Everything the snapshot knows about one symbol."""
    name: str                      # fully qualified symbol name
    definition: SourceLocation     # where the symbol is defined
    references: tuple[SymbolReference, ...]  # every place it is referenced


@dataclass(frozen=True)
class SnapshotHeader:
    """Identity and freshness information for a snapshot file."""
    commit: str                    # git commit the snapshot was built from
    pyrefly_version: str           # pyrefly version used to build it
    built_at: str                  # ISO-8601 timestamp


@dataclass(frozen=True)
class SymbolSnapshot:
    """The complete snapshot, loaded into memory.

    An immutable value object: it holds data read from the snapshot file
    and contains no logic.
    """
    header: SnapshotHeader
    symbols: dict[str, SymbolEntry]
```

### Read interface

```python
# apiv2/catalog.py — read-only contract

from typing import Protocol, Sequence

from .types import SnapshotHeader, SymbolEntry, SymbolReference, SymbolSnapshot


class SymbolCatalog(Protocol):
    """Read-only access to a snapshot.

    Implementations load a snapshot file and answer questions about it.
    They never modify the snapshot file.
    """

    @property
    def header(self) -> SnapshotHeader:
        """The snapshot header (commit, version, timestamp)."""
        ...

    def symbol_exists(self, symbol: str) -> bool:
        """Return True if the symbol exists in the snapshot."""
        ...

    def callers(self, symbol: str) -> Sequence[SymbolReference]:
        """Return every place that calls ``symbol``.

        Returns an empty tuple if the symbol exists but is never called.
        Raises :class:`SymbolNotFoundError` if the symbol is not in the
        snapshot at all.
        """
        ...

    def references(self, symbol: str) -> Sequence[SymbolReference]:
        """Return every place that references ``symbol`` in any way.

        Includes calls, imports, type annotations, base classes, etc.
        """
        ...

    def verify_freshness(self, current_commit: str) -> None:
        """Raise :class:`StaleSnapshotError` if the snapshot is stale."""
        ...
```

### Write interface

```python
# apiv2/harvest.py — build contract

from pathlib import Path

from .types import SymbolSnapshot


class SnapshotBuilder(Protocol):
    """Build contract for creating snapshots.

    Runs ``pyrefly check --report-scip`` once against the single
    ``index.scip``, parses the SCIP output, and returns an in-memory
    :class:`SymbolSnapshot`. Does not write to disk; callers are
    responsible for persistence. The build is *index-once, join-once* —
    not per-symbol queries.
    """
        ...
```

### CLI surface

```python
# apiv2/cli.py — command-line entrypoints

from pathlib import Path


def cmd_build(repo_root: Path, commit: str) -> None:
    """Build a snapshot and write it to disk.

    Side effects: writes ``apiv2/snapshot.json``.
    """
    ...


def cmd_callers(symbol: str, snapshot_path: Path) -> None:
    """Print every caller of ``symbol`` from the snapshot.

    Side effects: prints to stdout; exits nonzero on error.
    """
    ...
```

### Errors

```python
# apiv2/errors.py — error contract

class SnapshotError(Exception):
    """Base class for all snapshot-related errors."""
    ...


class StaleSnapshotError(SnapshotError):
    """Raised when the snapshot commit does not match HEAD."""
    ...


class IncompleteBuildError(SnapshotError):
    """Raised when a snapshot build was interrupted or is corrupted."""
    ...


class SymbolNotFoundError(SnapshotError):
    """Raised when a symbol is not present in the snapshot."""
    ...
```

## Patterns Considered

## Patterns Considered

The design-pattern cheat sheet supplies candidates, not prescriptions:

* **Repository — select.** The snapshot is a queryable store of domain facts
  (symbol definitions and their references). This is the organizing abstraction
  for `apiv2`.
* **Materialized View — candidate.** The snapshot is derived data with an
  explicit source version (commit). The commit guard enforces freshness.
* **Facade — retain narrowly.** `apiv2.cli` is the stable caller-facing surface
  over snapshot operations.
* **Cache-aside — reject.** A cache answers "unknown" as "absent." We need
  absence to be meaningful, not a cache miss.

## Pros and Cons of the Options

### Option 1: Stateless CLI oracle (ADR 0006)

Good: nothing to invalidate; freshness is structural; no process to own.
Bad: every question re-reads and re-parses the whole project (~294 MB memory,
about one second per question on `api/`). Answering "which functions have no
callers?" means running pyrefly once per symbol — slow and expensive.

### Option 2: Persistent LSP session (ADR 0007)

Good: repeated questions are cheap after the first one; the interface matches
what an editor sees in an IDE.
Bad: the slice now owns a process — startup handshake, shutdown, timeouts,
crash recovery. A missed change notification produces confidently wrong "no
callers" answers. Adds complexity without enough payoff when snapshot
generation is ~1 second.

### Option 3: Precomputed reference snapshot (chosen)

Good: corpus-wide questions are cheap local lookups; build cost is explicit and
one-time.
Bad: snapshot is stale by construction; must be rebuilt after edits; partial
builds must be detected.

## Test and Rollout Criteria

For the build step:

1. `apiv2 build` completes in under five seconds on `api/` and `bench/`.
2. The snapshot contains every discoverable symbol exactly once.
3. Every reference in the snapshot resolves to an existing file and line.
4. The commit hash in the snapshot matches `git rev-parse HEAD`.

For the query step:

1. `apiv2 callers api.repository._extract_repo_name` returns the expected
   callers from `api/repository.py:168` and `api/services/research.py`.
2. `apiv2 callers` on a symbol with no callers returns an empty result, not an
   error.
3. After editing a call site, `apiv2 callers` exits nonzero with a commit
   mismatch message until `apiv2 build` is re-run.
4. A partial build (interrupted `apiv2 build`) fails loudly rather than
   producing an incomplete snapshot.

## More Information

* `pyrefly check --report-scip` documentation:
  https://pyrefly.org/en/docs/scip/
* `pyrefly query` documentation:
  https://pyrefly.org/en/docs/query/
* SCIP format specification: https://github.com/scip-code/scip
* SCIP-to-LSIF conversion (optional future):
  `scip convert --from index.scip --to dump.lsif`
* [Design-pattern reference cheat sheet](https://iretha.github.io/design-patterns/cheat-sheet)
* [ADR 0006: apiv2 slice 1: pyrefly as a stateless CLI oracle](0006-apiv2-stateless-pyrefly-adapter.myst.md)
* [ADR 0007: apiv2 slice 1: one long-lived pyrefly language server](0007-apiv2-persistent-lsp-session.myst.md)
* [Full ADR template](adr-template-full.myst.md)
