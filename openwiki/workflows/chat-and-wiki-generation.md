---
type: workflow
title: Chat and Wiki Generation Workflows
description: Traces repository chat and asynchronous wiki-generation requests through retrieval, model streaming, task state, page post-processing, and local cache persistence.
tags: [workflow, chat, wiki-generation, streaming]
verified:
  - by: openwiki/0.9.0
    at: 2026-12-05T15:38:45.362Z
sources:
  - id: openwiki-source-965274a870615da26b0de779
    resource: repo://api/routers/wiki.py
  - id: openwiki-source-617f5f2737ea87c19c113612
    resource: repo://api/services/research.py
  - id: openwiki-source-b63c5d285e8748ebb68c4b09
    resource: repo://api/services/wiki/io.py
  - id: openwiki-source-e29613fdf740ae9dbfe8a9c7
    resource: repo://api/services/wiki/tasks.py
  - id: openwiki-source-a34c71bdf7a2fddbac30f06f
    resource: repo://azure-openwiki.yml
  - id: openwiki-source-d946d2db0e3011f41cb02487
    resource: repo://docs/openwiki-workflow.myst.md
  - id: openwiki-source-23775c3de52f3ab95a13cb8b
    resource: repo://README.md
  - id: openwiki-source-1e046b2675b52d9e13976e40
    resource: repo://scripts/openwiki_ado_pr.ps1
generated: { by: "omp", at: "2026-12-05T15:38:45.362Z" }
---

# Chat and Wiki Generation Workflows

Repository chat and wiki creation share the RAG-backed chat service and configured model streamers. The chat endpoint returns model output as it arrives; wiki generation orchestrates a task that reuses that stream to first choose a page structure and then create each page. For the shared repository/index lifecycle see [Repository Intelligence Architecture](../architecture/repository-intelligence.md), and for provider construction see [Model Provider Integrations](../integrations/model-providers.md).

This page describes the application's user-facing `/wiki/tasks` generation. The separate repository-level OpenWiki code wiki under `openwiki/` is an adjunct for navigation, not the application's generated wiki or a replacement for authored docs; see [Repository Quickstart](../quickstart.md). Its unattended updater is the ADO pipeline `azure-openwiki.yml`, which proposes changes through a review PR; the GitHub workflow is manual-only legacy automation.

## Repository chat

`POST /chat/completions/stream` validates that the request includes messages and that the last message is from the user, then delegates to `research_chat`. The WebSocket alternative accepts the same request and sends chunks over the socket. The service prepares or reuses a `RAG` object keyed by repository, provider/model, token, and normalized include/exclude filters; the retriever is shared across requests, while conversation history is rebuilt from the current request's alternating user/assistant turns.

For requests below the input threshold, `research_chat` queries the retriever and groups returned chunks by file, preserving line-range metadata in the prompt context. Retrieval errors are logged and result in an empty context rather than preventing the response. If the input is too large, context retrieval is skipped. The service selects a simple-chat or deep-research system prompt, gets model parameters from configuration, and creates a provider-specific `ChatStreamer`. It streams the prompt with context first; on a token-limit failure it retries without retrieval context and may emit a short-query guidance message if that fallback also fails. Other provider errors are returned in the stream with any provider-specific hint.

The HTTP route maps repository-not-indexed errors to HTTP 425 and invalid embedding/retriever setup to HTTP 500 before returning the event stream. WebSocket handling reports corresponding errors on the socket and closes it. Streaming provider errors after response creation are handled by the service's stream fallback, not by the route's initial setup exception mapping.

## Asynchronous wiki task lifecycle

`POST /wiki/tasks` submits a get-or-create request. `TaskRegistry` joins an already active task for the same repository key, returns `from_cache` when the matching repository/type/language cache exists, or starts a background task. A semaphore bounds concurrent repositories. Terminal task state remains in an in-memory registry for a configurable TTL, after which it is removed; task progress endpoints expose status and an SSE stream emits periodic progress until `done` or `error`.

A new task checks whether a repository index already exists and prepares it if necessary. It then determines a structure from the local repository file tree and README, asks the RAG chat service for an XML-like structure, and parses the result. Structure determination is fail-fast. The task next generates each declared page using bounded per-task page concurrency. Page prompts include the page title and repository file links; generated markdown has outer code fences stripped, then citations are normalized into host-specific repository links.

Each page generation is retried up to `DEEPWIKI_WIKI_PAGE_RETRIES` times. A page that still fails is retained as an error-placeholder page, so the task may complete even though an individual page contains an error message. Task-level failures instead set `FAILED` and preserve the error on task state.

## Cache and privacy boundary

Generated cache records are JSON files in the local `wikicache` directory, keyed by repository type, owner, repository, and language. Cache reads return no value when missing or unreadable; successful generation saves structure and pages with repository/provider/model metadata. The cache serialization deliberately stores `token=None`, not the request's access token. Task status responses likewise do not expose the token. The cache is distinct from the persisted repository embedding index and the in-memory task registry.

Cache lookup and task-status routes are exposed alongside task submission. The task SSE uses `progress` while active and terminal `done`/`error` events; if the in-memory task disappears before polling, the stream emits a task-unavailable error. Configure the concurrency, page-retry, and task-TTL environment variables according to local provider capacity and expected task duration.
