# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- Add `reflex-web/` code-graph viewer with Treeloom/Sigma rendering, Workbox snapshot caching, and loopback `POST /open` editor jumps
- Add `cerberus-ide/` host extension with active `.ipynb` cell capture (`GET /notebook`), Reflex service lifecycle commands, `dev`/`launch` Moon tasks, and `@vscode/test-electron` Extension Host tests
- Add `codium-shell/` desktop build, non-Spectre Windows overrides, and `rebrand_cerberus.py` Cerberus branding assets (`Cerberus.exe`, `cerberus-tunnel.exe`)
- Add `ide-extensions/` fork/Cargo (`pet.exe`) build pipeline and gitignored `.extensions/private/*.vsix` unpacking harness
- Add Neo4j Cypher adapter, logical snapshot export, and layered Reflex evaluation ports under Pyrefly strict mode
- Move scheduled updater to ADO
- Publish traceable pipeline evidence
- Add read-only MCP reader
- Deploy MyST docs after main validation
- Add privacy-bounded Langfuse task tracing
- Export run metrics to Langfuse
- Compare run metrics in Langfuse
- Summarize benchmark repeatability
- Compare benchmark variants across replicates
- Add declared metric direction scores
- Audit question set comparability
- Add bootstrap uncertainty intervals
- Add policy-driven benchmark promotion gates
- Generate changelog with git-cliff
- Add opt-in full Azure DevOps profile
- Add commit-keyed CodeQL mirror scan
- Add Betterleaks and scanner pipeline
- Add MyST report model
- Add per-stage summary formatter
- Add linear run pipeline
- Add run command
- Add optional MyST report output
- Add rerank stage
- Add purity stage
- Add generate stage
- Add SQL store, caches, and markdown claim splitter

### Changed

- Retire `docs/llms.txt` and `docs/llms-full.txt` from Git commits and enforce non-tracking in `scripts/check_generated_docs.py`
- Consolidate on the full Azure DevOps profile
- Retire results hierarchy and legacy commands
- Drop observability exporter
- Retire workflow graph and legacy modules
- Drop the Helix grammar path from markdown claims

### Documentation

- Refresh `README.md`, root `AGENTS.md`, `docs/tooling/moon-integration.myst.md`, and docs hygiene guides for `reflex-web`, `cerberus-ide`, `codium-shell`, `ide-extensions`, and retired `llms*.txt`
- Explain no-commit bump behavior
- Explain Git HTTP warning
- Refresh pages and claims for ADO
- Add router context guidance
- Add adjunct pilot plan
- Add agentic loop grand plan
- Record pilot baseline evidence
- Record reviewer-policy deferral
- Document solo-review policy
- Refresh repository knowledge
- Document observability operations
- Clarify ADO hosting authority
- Record prek switch execution
- Quote moon passthrough in PowerShell examples
- Add code search usage guidance
- Record verified pipeline definition writes
- Add capability matrix
- Reconcile matrix with the 2.11.1 release
- Align matrix with the .3 dist-tags
- Record the final .5 dist-tags
- Add the on-premises upgrade runbook
- Add 2026-12-08 handoff
- Remove 2026-12-08 handoff
- Document codemap as a tool
- Define benchmark output contract
- Phase-gate implementation reviews
- Accept ADR 0005

### Fixed

- Preserve push progress output order
- Route pipeline metadata reads over trusted HTTPS
- Honor process environment credentials
- Stabilize generated page ordering
- Preserve llms source bodies
- Regenerate
- Keep non-finite values out of summary
- Validate output usage before preflight
- Keep JSON summary schema stable
- Verify chained stages and rerank baseline
- Complete removal surface
- Close final report contract gaps
- Harden fail-under gate semantics
- Parse Python with the native tree-sitter grammar

### Performance

- Reduce validation-loop overhead

## [0.0.1] - 2026-12-04

### Added

- Add themes toggle to switch dark mode
- Adding support for Ollama client
- Fix bug and add Local Ollama toggle to FE
- Completed support for both local ollama and openAI/Gemini
- Add Bitbucket support
- Fix a bug
- Add local folder support
- Fix bug
- Fix Ollama client (#101)
- Make embedder support openai compatible model like qwen (#169)
- Now with delete (#177)
- Enable multi-arch Docker image builds and conditional login (#160)
- Implement authorization mode for wiki generation (#185)
- Add language configuration and API validation (#186)
- Lang config loaded by file name (#187)
- Add Portuguese Brazilian (pt-BR) language support  (#197)
- Add friendly tips for auth code validation (#201)
- Integrate Azure OpenAI support (#221)
- Add model existence check for Ollama integration (#227)
- Update github api with Enterprise endpoint support (#239)
- Save wiki section structure to server cache (#257)
- Cache repository configurations in frontend (#254)
- Optimize clone speed with `clone --depth=1 --single-branch` (#307)
- Using Amazon Bedrock models as embedding provider (#419)
- Support more models (#420)
- Add LaTeX math formula rendering support (#499)
- Allow configuring the OpenRouter base URL and raise its timeout (#620)
- Add Helm chart (#621)
- Add offline chunking preview
- Implement cAST splitting and fix byte-offset slicing
- Add summary and deterministic sampling modes
- Add retrieval evaluation harness
- Make the bench prove it is measuring something
- Generate de-leaked retrieval questions
- Add generation spot-check
- Add Voyage embedders, including contextualized chunks
- Pin Voyage output dimension to 1024 by default
- Report token headroom before Voyage runs
- Add reranker evaluation harness
- Measure payload purity, and record that structure does not improve it
- Measure target coverage, completing the budget trade-off
- Optional Voyage reranker after retrieval
- Restrict generation checks to impl-heavy modules
- Add contextual embedding transformer for voyage-context-4
- Extract module symbols and classify context coverage
- Rank, rerank and assemble retrieval context
- Add retrieval-backed generation diagnostic
- Add local pplx-0.6b server and calibration
- Add Decider reranking calibration
- Add preflight cost quotes
- Add embedding cost quotes
- Add live evaluation CLI and typed run artifacts
- Add workflow kernel and decider node
- Cap corpus files and split oversized context groups
- Implement ADR 0002 documentation hygiene, size caps, and llms.txt
- Implement ADR 0001 results publishing and indexing hierarchy
- Add mypy
- Add bench prototype
- Redesign bench module
- Add Windows workflow diagnostics
- Enforce PR validation and changelog workflow
- Integrate Azure DevOps Test Plans
- Add policy-gated PR workflow
- Streamline PR completion workflow
- Add one-shot PR ship command
- Show ship progress during long waits
- Stream Git push progress

### Changed

- Remove unused models
- Replace provider if-else chains in simple_chat with a ChatStreamer (#546)
- Remove duplicated document processing. (#559)
- Update git repository cloning mechanism. (#570)
- Split CLI command groups
- Split run and report CLI
- Split inspect CLI commands
- Split results models and rendering
- Isolate results rollback helpers
- Separate workflow responsibilities
- Simplify workflow and runner paths

### Documentation

- Change valid heading size
- Fix api install instructions and project structure (#433)
- Add branch handoff for the chunking experiment
- Record the Voyage 4 results in the handoff
- Reranker results and the collapsed chunking gap
- Split the handoff into an entry point and four focused notes
- Add working notes for parallel agents
- Record reranker, impl-heavy prose and pipeline decisions
- Reflect runtime components and completed hygiene in the handoffs
- Short design for retrieval-backed page diagnostic
- Plan retrieval-backed page diagnostic
- Retrieval-backed page diagnostic result
- Record diagnostic outcome and close Phase 2 gate
- Classify diagnostic gaps by computed symbol coverage
- Scope the graph-retrieval conclusion to module pages
- Settle local bench interface and operating point
- Preserve Decider reranking benchmark
- Add research references and verification note
- Record locate state and training-range constraints
- Add benchmark planning and research notes
- Clear root readme
- Add bench-results hierarchy and documentation hygiene
- Mark ADR 0001 and ADR 0002 as accepted
- Harden ADR 0001 and ADR 0002 with reviewer feedback
- Require deterministic ADR-002 guards
- Archive falsified test-target guard research
- Add project README
- Add progressive routers throughout docs
- Summarize ADRs in router
- Initialize repository wiki
- Persist wiki indexes and claims
- Migrate active documentation to MyST
- Add audience-specific contribution guides
- Refresh router table of contents
- Refresh generated indexes
- Expand agent documentation guidance
- Align agent PR workflow

### Fixed

- UI changes
- Customized API port
- Add git to docker Image to fix git clone errors
- Repo_url is empty when ask but failed (#128)
- Default model is missing in asking (#149)
- Support token re-input when refreshing wiki for private repositories (#167)
- Corrected non-default port extraction for self-hosted gitlab (#209)
- Fix generate error for the same repo name but different owner name (#203)
- Prevent infinite logging loop caused by file changes triggering log writes (#210)
- Add API routes for auth/validate and auth/status to fix 404 errors (#199)
- Compatible for old version wiki cache #215 (#218)
- Select force utf-8 in japanese enviroment (#242)
- Move log file to parent directory to avoid infinite logging loop (#250)
- Add IgnoreLogChangeDetectedFilter for logging to ignore changes (#253)
- Pass 'include' params to API (#268)
- Detection of repository type for self hosted instances (#381)
- URL-encode access tokens to handle special characters (#401)
- Dashscope 在聊天接口中的流式集成问题 (#404)
- Use explicit file paths instead of glob for dev watcher (#414)
- Improve embedding diagnostics and handle invalid db (#423)
- Docker build font timeout and deprecated Google embedding model (#477)
- Replace bare except clauses with Exception in rag and websocket (#476)
- Updating/fixing ollama url, now with zst compression (#481)
- Update Bitbucket clone auth to use API token scheme (#509)
- Fix repo relative path. directly use `Repo.save_path`. (#575)
- Fix how line anchor and file url generated. should be directly based on ctx.type. (#573)
- Try recovery from truncated xml string (#574)
- Keep deep research continuations on current topic (#617)
- Fall back to GBK decoding for non-UTF-8 files and README (#618)
- Match file filters against paths relative to the repository root (#624)
- Keep chat history scoped to each request (#625)
- Export wikis whose repository name is not ASCII (#626)
- Percent-encode wiki file links (#629)
- Pass file filters to the wiki structure step by keyword (#628)
- Fall back to the bundled config file when DEEPWIKI_CONFIG_DIR lacks it (#630)
- Use the shared WebSocket URL helper in slides and workshop pages (#622)
- Decode XML entities in wiki structures salvaged by regex (#631)
- Actually install certificates from CUSTOM_CERT_DIR (#623)
- Keep doc comments with the item they document
- Pace embedding batches and honour Retry-After
- Stop reporting an end line past the end of the file
- Pass the pacing budget to the cached query embeddings
- Measure purity only among hit chunks
- Select cached vectors by budget, not just variant
- Include sibling module file in diagnostic module unit
- Always index the diagnostic page modules
- Report reranker fallback and isolate model caches
- Isolate Decider evaluation caches
- Make Decider cache reuse safe
- Remove redundant dockerfiles and helm charts
- Align decider schema and contextual query embeddings
- Cleanup and organizing of docs
- Add AGENTS.md remove redundant README.md
- Make bench publishing transactional
- Publish function workflow results faithfully
- Resolve bench as uv workspace member
- Remove redundant ci for docker/helm
- Cleanup upstream artifacts
- Add pypi packages for diagnostics
- Segmentate uv projects
- Document doc spike
- Fixups
- Verify local main synchronization
- Clarify queued validation progress

### Performance

- Reuse prepared RAG retriever across requests (#619)

<!-- generated by git-cliff -->
