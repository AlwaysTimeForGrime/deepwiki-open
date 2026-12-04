---
type: architecture
title: Repository Intelligence Architecture
description: Describes how the FastAPI service acquires repositories, builds persistent code indexes, and serves retrieval-backed analysis and generated views.
tags: [architecture, api, repository-indexing, retrieval]
verified:
  - by: openwiki/0.9.0
    at: 2026-12-04T19:16:07.938Z
sources:
  - id: openwiki-source-7a0fd883429b1c5d382d41ca
    resource: repo://api/main.py
  - id: openwiki-source-3e161b1b157d240b73ad2ed1
    resource: repo://api/rag/pipeline.py
  - id: openwiki-source-2d8fa6067d9e9b491be82566
    resource: repo://api/routers/repo.py
  - id: openwiki-source-965274a870615da26b0de779
    resource: repo://api/routers/wiki.py
  - id: openwiki-source-f8fd65c3ad65d89bcd73f4b5
    resource: repo://api/services/codemap.py
  - id: openwiki-source-d946d2db0e3011f41cb02487
    resource: repo://docs/openwiki-workflow.myst.md
  - id: openwiki-source-112653815ecb1506042bafa1
    resource: repo://myst.yml
  - id: openwiki-source-ad4f0c94121857bb5458bd25
    resource: repo://scripts/generate_llms_txt.py
generated: { by: "omp", at: "2026-12-04T19:16:07.938Z" }
---

# Repository Intelligence Architecture

The API is the repository-facing application in this experimental project. Its FastAPI entrypoint composes system, auth, repository, wiki, chat, and codemap routers. Repository acquisition and indexing feed the retrieval layer; chat, wiki generation, and codemap workflows consume that capability through service boundaries rather than owning separate indexing implementations.

## Runtime boundaries

`api.main:app` builds the FastAPI application, applies CORS middleware, and includes the router modules. Running `python -m api.main` starts Uvicorn on `PORT` (default `8001`); development mode enables reload and adjusts the watched API paths to exclude logs. The root endpoint reports routes discovered from the mounted application.

The HTTP surface divides responsibilities: `/repo` prepares indexes and reports readiness; chat and wiki routers expose generation workflows; codemap offers streamed analysis and repository-file access; system endpoints expose health and model/language configuration. This makes the routers the transport boundary while services and `api.rag` implement work.

## Repository acquisition and index lifecycle

`Repo` accepts either a local path or a remote URL. Local repositories are used in place; supported GitHub, GitLab, and Bitbucket URLs are cloned into the configured repository storage. Remote clones use a shallow, single-branch checkout. The `DatabaseManager` in `api.rag.pipeline` resets its in-memory state, resolves the repository, establishes repository and database paths, then prepares an index.

Index preparation first attempts to load a saved `LocalDB` state. It reuses transformed documents when the state contains usable embeddings; load errors or databases with no usable vectors fall through to rebuilding. Rebuild enumerates eligible source files through the configuration file iterator, reads text, skips oversized files, and attaches path/type/code metadata. The transformation pipeline structurally chunks code, tracks line ranges for fallback chunks, embeds the chunks, and persists the LocalDB state under the database storage directory. Embedding provider and repository filtering options come from API configuration and request inputs.

`POST /repo/prepare` is a server-sent event stream. It immediately returns for a warm index; otherwise it starts indexing as an asynchronous task and emits periodic progress heartbeats while shielding the task from heartbeat timeouts. The stream ends with `done` on success or `error` with the task exception. `/repo/index/status` provides a separate readiness probe.

## Retrieval-backed features

`api.rag` supplies the common retrieval preparation and RAG components used by API services. The codemap workflow demonstrates the full path: it prepares a retriever with repository and filtering options, retrieves chunks for the question, groups context by source file and line range, and asks the configured model to produce a typed codemap. A later enrichment step can add diagrams and guides; if enrichment fails, the valid skeleton remains usable. Citation ranges are grounded by locating quoted snippets in repository files rather than trusting model-supplied line numbers. The file-reading endpoint resolves repository-relative paths and rejects directory traversal and symlink escapes.

Chat and wiki generation are adjacent consumers of repository context and provider integrations; their request-level behavior is covered in [Chat and Wiki Generation Workflows](../workflows/chat-and-wiki-generation.md). Provider configuration, embeddings, and model clients are covered in [Model Provider Integrations](../integrations/model-providers.md).


## Repository-level OpenWiki boundary

The API's `/wiki/tasks` endpoint submits a runtime repository-indexing and wiki-generation task; it is distinct from the repository's `openwiki/` code-navigation wiki. OpenWiki is a generated, claim-backed adjunct to authored documentation. `myst.yml` excludes `openwiki/**` from the MyST site, and the LLM corpus generator enumerates `docs/` only. See [OpenWiki workflow](../../docs/openwiki-workflow.myst.md) for regeneration and review.

## Persistence and operational boundaries

Repository checkouts and serialized embedding databases are local application state. A successful readiness check means the expected database file exists; the prepare stream's warm-index check does not validate every persisted vector. A malformed state or one without usable embeddings is recovered by rebuilding during database preparation. Configurable inclusion/exclusion filters determine which repository files enter the index.

The API and its dependencies are managed as a separate Python project in `api/`; the reusable experiment/evaluation package lives under `bench/`. See [Development and Repository Guards](../operations/development-and-guards.md) for project commands and repository-level checks.
