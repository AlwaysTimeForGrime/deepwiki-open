# CodeGraphContext — hands-on evaluation (2026-12-09)

Study of `codegraphcontext` 0.6.15 (PyPI, released 2026-12-08, MIT, alpha, single maintainer)
against this repository. Purpose: decide whether it is useful beside Codemap MCP, and extract
design lessons for our own agent-facing code-intelligence tooling.

Everything below was measured, not read. Commands are in the last section so the run can be repeated.

## Verdict

A serious, unusually well-documented alpha with a genuinely interesting resolution design, and a
set of correctness defects that make its headline metrics unusable as-is for gating decisions.

- **Useful for:** symbol lookup, same-file call tracing, complexity ranking, architecture diagrams,
  and as a second opinion beside Codemap.
- **Not useful for:** dead-code decisions, cross-module caller answers, or "god node" reports.
  Those three are the parts an agent is most likely to trust blindly.
- **Distinguishing feature:** the graph separates `CALLS` from `HEURISTIC_CALLS` and carries a
  9-tier resolution confidence. This is the right idea and we should copy it.

## Environment

| Item | Value |
| --- | --- |
| Package | `codegraphcontext` 0.6.15 |
| Interpreter | CPython 3.11.18, isolated `uv` venv in `%TEMP%\opencode\cgc-venv` |
| Backend | `relate` (in-process Cypher; the documented Windows default) — passed as `--database relate --db-path <temp>` |
| SCIP | effectively **on**: the existing global `~/.codegraphcontext/.env` sets `SCIP_INDEXER=true` |
| Graph store | `%TEMP%\opencode\cgc-graph` (throwaway; project venvs untouched) |

Two pre-existing machine-side facts that matter for reproducing this: CGC was already installed
globally (`uv tool`), and the global config had `DEFAULT_DATABASE=neo4j` with no credentials, so
`cgc doctor` exits 1 with `Falling back to default` / `Neo4j credentials not configured`. The run
below overrides the backend explicitly, which is why it works.

## Run 1 — indexing this repository

```
Total scanned files 748      (.py 221, .html 1, .rs 1 parsed; rest are generic File nodes)
Function nodes      1628
Class nodes         240
CALLS edges         8621     <-- reported; see the discrepancy below
Index seconds       116.53   <-- reported
```

Phase timings (seconds / share): `scip_index` 21.38 (18.4%), `pre_scan` 3.60, `write_nodes` 10.11,
`write_imports` 0.27, `supplement` 3.43, `inheritance` 0.11, `calls_resolve` 0.91, `calls_write` 0.57,
**`scip_calls` 76.10 (65.3%)**. Discovery was 0.04 s.

Notes:

- `_build/` (5,325 files of Sphinx output) was correctly excluded — but only because `.gitignore`
  lists it. `build/` is in CGC's default ignore list, `_build/` is not, and CGC writes its own
  `.cgcignore` from that list. A Sphinx repo without a `.gitignore` entry would parse its build output.
- 748 files versus 470 tracked: the difference is untracked-but-valid sources plus `.md`/`.json`/
  `.yaml`/`.toml`/`.sh` files, which become minimal `File` nodes with no parsing.
- SCIP for Python consumed 65% of index time. Resolution quality below is therefore the **best case**,
  not the default Tree-sitter experience.

## Graph contents (queried directly)

Node labels: `Variable` 5197, `Parameter` 2665, `Function` 1628, `File` 748, `Module` 261,
`Class` 240, `Directory` 115, `ExternalClass` 21, `Repository` 1, `Struct` 1.

Relationship types: `CONTAINS` 7929, `HAS_PARAMETER` 2665, `CALLS` 2359,
`IMPORTS` 1828, `HEURISTIC_CALLS` 864, `INHERITS` 119.

### Discrepancy 1 — the summary overstates call edges by 2.7x

Reported `CALLS edges 8621`. Stored: `CALLS` 2359 + `HEURISTIC_CALLS` 864 = **3223**.
`8621 / 3223 = 2.67`. The CLI number appears to count call *sites* seen during parsing before
merge-key deduplication, but it is presented as the graph's edge count.

### Discrepancy 2 — reported index time is half the real elapsed time

`Index seconds (total) 116.53`, then `Successfully finished indexing ... in 236.81 seconds`; wall
clock 238.2 s. The ~120 s gap is unphased work after the timed pipeline. The docs state the phase
rows never add up to more than the total — true for the table, misleading for the run.

## Resolution quality

`resolution/calls.py` scores nine tiers: 1.00 explicit `this/self/super`, 0.95 same-file, 0.88
inferred receiver + FQN import, 0.72 short-name fallback, 0.90 unique short name, 0.85 qualified
import, 0.70 FQN path-substring, **0.25 alphabetical-first of multiple candidates**, **0.08 same-file
fallback**. Tiers 1/2/5/6 are labelled `EXTRACTED`, 3/4/7 `INFERRED`, ≥8 and unresolved externals
`AMBIGUOUS`. Edge type `HEURISTIC_CALLS` is used at the low end.

That is the most honest thing in the codebase, and it is also where the problems live.

### Discrepancy 3 — 68% of heuristic edges collapse onto one common name

Of 864 `HEURISTIC_CALLS` edges, **591 point at a symbol named `get`** (a method in
`api/services/wiki/tasks.py:150`). In-degree for that node: `CALLS` 21, `HEURISTIC_CALLS` 591.
`.get()` on dicts, requests and caches is being name-matched to a user-defined method.

### Discrepancy 4 — the "God Nodes" report is that artifact

`cgc report` ranked `Function get (wiki/tasks.py) in-degree 612` as the top god node. 612 = 21 + 591,
i.e. **96.6% heuristic**. #2 and below are similar (`split` 44, `json` 24, `quote` 21). The report
carries no confidence annotation, so its single most prominent insight is noise.

### Verified false negative — calls inside `@property` bodies

| Symbol | Ground truth | Graph |
| --- | --- | --- |
| `_extract_repo_name` (`@staticmethod`) | called at `api/repository.py:168` inside `@property name` | 0 callers |
| `init_sync_client` | called at `api/clients/anthropic.py:102` inside `@property sync_client` | 0 callers, flagged dead |

Supporting measurement, whole repo:

- 32 functions decorated `@property`; only **4** have any outgoing `CALLS` edge.
- 9 functions decorated `@staticmethod`; only **1** receives any call.

Hypothesis (not yet isolated to a single cause): calls emitted from a decorated getter body are
misattributed or dropped. Decorator handling is visibly fragile elsewhere — `api/repository.py`
contains a fabricated node named `_exception_cleanup().wrapper` at line 21, a decorator factory
expression used as a symbol name.

### Verified false positive — dead code

`cgc analyze dead-code` labels `is_token_limit_error` **high** confidence, but it is called at
`api/services/research.py:269` and imported at line 5. The list is otherwise dominated by
polymorphic implementations: all 8 `respond_stream` overrides and all 4 `_build_client` overrides in
`api/chat/_stream.py` are "dead", because calls arrive through an ABC factory and receive no edge.
In a strategy-pattern codebase the report is mostly ABC implementations — low signal, high volume.

Complexity ranking, by contrast, looked sound: top entries are `main` in `scripts/eval_*.py` (55, 43,
34), `validate_bundle` 37, `research_chat` 34 — plausible real hotspots.

## Cross-backend check — embedded Relate vs Neo4j

Same commit, same source, same settings; the only variable is the storage engine. Neo4j was a managed
Aura instance over `neo4j+s://`; Relate ran in-process.

| Measure | Relate | Neo4j (Aura) |
| --- | --- | --- |
| Variable / Parameter / Function | 5197 / 2665 / 1628 | identical |
| File | 748 | 749 |
| `CALLS` / `HEURISTIC_CALLS` / `IMPORTS` / `INHERITS` | 2359 / 864 / 1828 / 119 | identical |
| `@property` functions with any outgoing `CALLS` | 4 of 32 | 4 of 32 |
| heuristic edges landing on `get` | 591 | 591 |
| callers of `_extract_repo_name` | 0 (wrong) | 0 (wrong) |
| `cgc report` top god node | `get`, 612 | `get`, 612 |

The single extra `File` is this note, written between the two runs.

What this buys: it removes the objection that these are artifacts of an unusual embedded engine.
Resolution runs in `pipeline.py` / `resolution/calls.py` before persistence, so the backend cannot
change which edges exist — the comparison confirms that rather than discovers it. **Backend choice
affects throughput, memory and concurrency; it does not change answer quality.** Anyone deciding
between Relate and Neo4j for this tool should decide on operational grounds only.

What it does not establish: Neo4j-specific query behaviour (statement timeouts, planner differences on
recursive patterns), multi-repository scoping, or the MCP layer beyond the probes below. One repository,
one language, one commit.

Operational note worth keeping: the Aura job was reported as `An error occurred during indexing:
Transaction failed` after its connection dropped while the machine was suspended — yet the graph was
complete and matched every count above. Job status and graph state are independent, the job table is
in-memory and dies with the process, and nothing in the tool answers "is this index complete?" after
the fact. Verify by counting, never by exit code.

## Agent-facing contract audit (MCP + REST)

30 tools. Served identically over stdio (`cgc mcp start`) and HTTP (`cgc api start`, `/api/v1/tools/call`,
`/api/v1/mcp`). Verified round-trip against a local gateway.

| Probe | Result | Assessment |
| --- | --- | --- |
| `find_code {query}` | returns stored source text | Works; exfiltrates source because `INDEX_SOURCE=true` |
| `find_callers is_token_limit_error` | `success: true`, 0 results | **Silent false negative** — a real caller exists |
| `find_callers ... repo_path: C:\does\not\exist` | `success: true`, 0 results | **No path validation**, while `get_repository_stats` correctly errors `Repository not found` |
| `query_type: bogus_type` | `{"status":"error","error":"Invalid tool arguments"}` | Does not name the field or the valid enum |
| `GET /health` | `{"status":"ok"}` | Liveness only, not readiness (as documented) |
| startup | warns loudly: runs **without authentication** and without Host validation | Good warning, insecure default |

Schema-level problems visible in `tool_definitions.py`:

- `analyze_code_relationships.query_type` is a 15-value enum with **no per-value descriptions**.
  `find_callers` vs `find_all_callers` (direct vs transitive) is unguessable from the schema.
- `context` is documented as "acts as a file path ... or a numeric string (e.g., depth/limit)
  depending on the query type" — overloaded, typed `string`. This is the kind of parameter that
  makes agents fail silently.
- Backend leaks on a non-Neo4j install: `graph_name` is described as "Name of the FalkorDB graph";
  `visualize_graph_query` says "Generate a Neo4j visualization URL".

The published docs explain all of this correctly. **The documentation is better than the contract the
agent actually receives**, which is the opposite of the usual failure and worth noting for our own
tooling: writing good prose does not fix a bad schema.

## Security and hygiene

- `INDEX_SOURCE` defaults **true**: function bodies are persisted and returned by `find_code`.
  `REDACT_SECRETS` defaults **false**. Any bundle, report, or tool response can contain source.
- Indexing **writes `.cgcignore` into the repository root** (`ensure_default_cgcignore`). It appeared as
  untracked `?? .cgcignore` on both runs, and was removed both times. Every index run recreates it.
- The HTTP gateway is documented as binding `0.0.0.0` by default (`cgc api start` without `--host`) and
  is unauthenticated unless `CGC_API_KEY` is set. Not re-measured here — every probe used an explicit
  `--host 127.0.0.1`, and startup warned loudly that authentication was off.
- No LLM calls in indexing or query answering — `ANTHROPIC_*`/`OPENAI_*` are used only by
  `viz/server.py` and `cli/config_manager.py`. No hidden token cost.
- Supply chain: alpha, one maintainer, no PyPI provenance attestations on 0.6.15.

## What to adopt into our own tooling

1. **Tiered resolution with the tier stored on the edge**, and a separate edge type for heuristic
   inferences. We currently have no equivalent split between "resolved" and "guessed".
2. **Confidence labels (`EXTRACTED` / `INFERRED` / `AMBIGUOUS`) as first-class output**, so a consumer
   can filter rather than trust.
3. **Report metrics must exclude heuristic edges.** CGC does not, and its top god node is 96.6%
   heuristic. Any fan-in/coupling metric we ship should be computed over resolved edges only.
4. **A published property contract** including what *not* to substitute (`line_number`/`lang`/
   `complexity` on `Function`, `language` on `File`).
5. **Async indexing acknowledged by job ID with mandatory polling**, jobs explicitly non-durable.
6. **Cross-check discipline at the tool boundary**: never answer a negative from an empty result set
   without distinguishing "no match" from "unresolvable" and "bad input".

## What to avoid

- Treating `analyze dead-code`, `find_callers`, or `god nodes` as decision-grade.
- Wire it into CI gates on a repo with ABCs, properties, or common method names (`get`, `run`,
  `split`, `json`).
- Exposing its HTTP gateway without `CGC_API_KEY` and a loopback bind.
- Sharing bundles or reports from private repositories without checking stored source.

## Upstream issue candidates

1. `CALLS` summary count (8621) does not match stored edges (3223).
2. "Index seconds (total)" is roughly half the actual elapsed time.
3. Calls inside `@property` getters are unresolved (4/32 properties have outgoing edges; 2 verified cases).
4. `HEURISTIC_CALLS` name-collision funnel: 591/864 edges converge on `get`, and `cgc report` ranks it #1.
5. `get_repository_stats` validates the repo path; `analyze_code_relationships` does not.
6. Invalid enum in `analyze_code_relationships` returns `Invalid tool arguments` with no field detail.
7. Empty result sets are returned as `success: true` with no distinction between no-match and unresolvable.
8. Generated default `.cgcignore` omits `_build/`; indexing creates the file inside the repository.

## Reproduction

```powershell
$v = "$env:TEMP\opencode\cgc-venv"
uv venv --python 3.11 $v
uv pip install --python "$v\Scripts\python.exe" "codegraphcontext>=0.6.15"

$cgc = "$v\Scripts\cgc.exe"
$db  = "$env:TEMP\opencode\cgc-graph"

& $cgc --database relate --db-path $db index "C:\Projects\deepwiki-open.hygiene.new"
& $cgc --database relate --db-path $db stats "C:\Projects\deepwiki-open.hygiene.new"
& $cgc --database relate --db-path $db analyze callers _extract_repo_name
& $cgc --database relate --db-path $db analyze dead-code
& $cgc --database relate --db-path $db analyze complexity --threshold 12
& $cgc --database relate --db-path $db query 'MATCH (a)-[r]->(b) RETURN type(r) AS rel, count(*) AS c ORDER BY c DESC'
& $cgc --database relate --db-path $db report --repo "C:\Projects\deepwiki-open.hygiene.new" --output "$env:TEMP\opencode\CGC_REPORT.md"
& $cgc --database relate --db-path $db api start --host 127.0.0.1 --port 8099
```

Server backend, without writing credentials to a config file — inject them per process:

```powershell
$env:NEO4J_URI      = 'neo4j+s://<instance>.databases.neo4j.io'
$env:NEO4J_USERNAME = '<user>'
$env:NEO4J_PASSWORD = '<password>'      # must hold a role with database access, not just PUBLIC
$env:NEO4J_DATABASE = 'neo4j'

& $cgc --database neo4j list
& $cgc --database neo4j index "C:\Projects\deepwiki-open.hygiene.new"
& $cgc --database neo4j query 'MATCH (a)-[r]->(b) RETURN type(r) AS rel, count(*) AS c ORDER BY c DESC'
```

Credentials come from the process environment, which takes precedence over `~/.codegraphcontext/.env`,
so nothing has to be persisted. A user that authenticates but has only the `PUBLIC` role fails with
`Forbidden: ACCESS on database 'neo4j' is not allowed` — distinct from `Unauthorized`, which means the
password itself was rejected.

`cgc query` returns JSON; every figure in this note came from it or from the CLI output above.
The temp graph directory and venv can be deleted at any time; nothing was installed into `api.venv` or
`bench.venv`.

## Open questions

- Is the property-getter gap Python-specific, or a general decorator-body attribution bug?
  Re-running with `SCIP_INDEXER=false` would separate SCIP's contribution from the Tree-sitter path.
- Does the `get` funnel come from tier 5 (unique short name) or tier 8 (alphabetical-first)? The edge
  payload carries a confidence value; grouping heuristic edges by confidence would answer it.
- Would `INDEX_VARIABLES=false` shrink the graph meaningfully (5,197 `Variable` nodes) without
  hurting call resolution?

Settled by the cross-backend check: **which storage engine is used does not affect any of the findings.**
The open questions are all in the resolution layer and are answerable on the local Relate graph.
