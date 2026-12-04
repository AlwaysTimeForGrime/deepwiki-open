---
type: integration
title: Model Provider Integrations
description: Describes how JSON and environment configuration select generation clients and embedding clients for the API, and identifies provider-specific operational requirements.
tags: [integrations, models, providers, configuration]
verified:
  - by: openwiki/0.9.0
    at: 2026-12-04T19:16:07.938Z
sources:
  - id: openwiki-source-974d76e83d0299126f63f73b
    resource: repo://api/chat/_stream.py
  - id: openwiki-source-34d5f04a688c1ea3ce5e82bc
    resource: repo://api/clients/litellm.py
  - id: openwiki-source-21d85d8e7d85d9fa5d60e9f9
    resource: repo://api/config.py
  - id: openwiki-source-a34c71bdf7a2fddbac30f06f
    resource: repo://azure-openwiki.yml
generated: { by: "omp", at: "2026-12-04T19:16:07.938Z" }
---

# Model Provider Integrations

The API keeps model choices and client construction behind configuration and client adapters. `generator.json` lists generation providers, default models, and model-specific parameters; `embedder.json` independently selects an embedding client, model, and batch size. `api.config` resolves configured client class names and exposes factories consumed by chat, wiki, and RAG workflows.

## Configuration loading

The default configuration directory is `api/config/`. `DEEPWIKI_CONFIG_DIR` can override individual JSON files: when a named file exists there it is loaded instead of the bundled file; a missing custom file falls back to the bundled default for that filename. Nested string values support `${ENV_VAR}` placeholders. If a variable is unset, the placeholder remains as text and a warning is logged. Configuration parse/load errors are logged and return an empty configuration, so malformed custom files can leave provider/model settings unavailable.

At import, the loader reads credentials such as OpenAI, Google, OpenRouter, LiteLLM, and AWS variables, loads provider definitions, and maps configured `client_class` names to client classes. `get_model_config(provider, model)` resolves the named provider, requires a configured client, chooses the provider default when no model is passed, and returns model parameters for the requested or configured default model. For Ollama, model options are shaped separately from other providers.

## Generation clients

`ChatStreamer` is a provider-keyed registry: provider implementations register through subclass creation, and `create` chooses the streamer for the requested provider/model. Provider-specific streamers adapt the upstream API to an async iterator of text. OpenAI-compatible clients share an adapter; Ollama and OpenRouter have dedicated stream implementations. `api.clients` centralizes the client exports, mixing upstream AdalFlow clients with project adapters for LiteLLM, OpenRouter, Bedrock, Dashscope, Ollama, Google embeddings, and Anthropic on Bedrock.

The LiteLLM adapter subclasses the OpenAI client because LiteLLM exposes the OpenAI-compatible API. It resolves `LITELLM_BASE_URL` (default `http://localhost:4000`), ensures a `/v1` suffix, and initializes synchronous and asynchronous OpenAI SDK clients using `LITELLM_API_KEY` (or the adapter's dummy default when absent). Other providers need their corresponding credentials or endpoint configuration when selected; the supported environment variables and setup are documented in `api/README.md`.

## Repository OpenWiki updater

The separate ADO `azure-openwiki.yml` task runs the OpenWiki CLI with `OPENWIKI_PROVIDER=openai` and `OPENWIKI_MODEL_ID=gpt-5.6-terra`; connector and optional tracing keys come from protected pipeline variables. This automation configuration is separate from the API's `api/config.py` provider profiles and client factories, so changing the updater model does not change runtime API provider selection.


## Embedding clients

`DEEPWIKI_EMBEDDER_TYPE` selects the embedding profile; the bundled default is OpenAI. `get_embedder_config` and `get_embedder` resolve the matching profile for OpenAI, Ollama, Google, or Bedrock, construct its model client, and pass the configured model kwargs to AdalFlow's `Embedder`. Batch size is applied to the resulting embedder when configured. The bundled profile defaults are OpenAI `text-embedding-3-small`, Ollama `nomic-embed-text`, Google `gemini-embedding-001`, and Bedrock `amazon.titan-embed-text-v2:0`; batch sizes and vector dimensions are profile-specific.

Embeddings feed the repository indexing pipeline described in [Repository Intelligence Architecture](../architecture/repository-intelligence.md). Generation stream behavior and its API consumers are traced in [Chat and Wiki Generation Workflows](../workflows/chat-and-wiki-generation.md). Keep credentials in environment configuration rather than committing secrets; remote model inference and embeddings can transmit repository-derived prompts or source context to the selected provider.
