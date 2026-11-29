"""Compile benchmark recipes into workflows without CLI dependencies."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .workflow import (
    BenchWorkflow,
    DeciderNode,
    FunctionNode,
    GenerateNode,
    PurityNode,
    RerankNode,
    RetrieveNode,
    WorkflowEdge,
)


_NODE_CLASS_BY_COMMAND = {
    "retrieve": RetrieveNode,
    "retrieval": RetrieveNode,
    "rerank": RerankNode,
    "purity": PurityNode,
    "generate": GenerateNode,
    "decider": DeciderNode,
    "function": FunctionNode,
}


def _known_node_fields(commands: Sequence[str]) -> set[str]:
    fields: set[str] = set()
    for command in commands:
        node_cls = _NODE_CLASS_BY_COMMAND.get(command.strip().lower())
        if node_cls is not None:
            fields.update(node_cls.model_fields)
    return fields - {"id", "kind", "version"}


class RecipeError(ValueError):
    """Invalid recipe configuration or override, independent of presentation."""

    def __init__(self, message: str, *, hint: str | None = None,
                 code: str = "config_error", exit_code: int = 2) -> None:
        super().__init__(message)
        self.hint = hint
        self.code = code
        self.exit_code = exit_code


@dataclass(frozen=True)
class RecipeSettings:
    config: dict[str, Any]
    config_path: Path


def _cfg(config: dict[str, Any], dotted: str, default: Any = None) -> Any:
    node: Any = config
    for part in dotted.split("."):
        if not isinstance(node, dict) or part not in node:
            return default
        node = node[part]
    return node


def _path(value: Any, base: Path) -> Path | None:
    if value in (None, ""):
        return None
    path = Path(str(value)).expanduser()
    return path if path.is_absolute() else (base / path).resolve()


@dataclass(frozen=True)
class CompiledRecipe:
    workflow: BenchWorkflow
    repo: Path | None = None
    questions: Path | None = None
    out_dir: Path | None = None


def _extract_context_overrides(
    raw: Mapping[str, Any], base_dir: Path
) -> dict[str, Path]:
    overrides: dict[str, Path] = {}
    params = raw.get("params")
    sources = [raw]
    if isinstance(params, Mapping):
        sources.append(params)
    for source in sources:
        for key in ("repo", "questions", "out_dir"):
            value = source.get(key)
            if isinstance(value, str) and value.strip():
                resolved = _path(value, base_dir)
                if resolved is not None:
                    overrides[key] = resolved
    return overrides


def _parse_k_values(value: Any) -> list[int]:
    if isinstance(value, bool):
        raise ValueError("k values must be integers")  # noqa: TRY004 -- preserve validation behavior
    if isinstance(value, int):
        return [value]
    if isinstance(value, str):
        return [int(part.strip()) for part in value.split(",") if part.strip()]
    return [int(item) for item in value]


def _map_command_params(params: Mapping[str, Any]) -> dict[str, Any]:
    mapped = dict(params)
    if "strategy" in mapped and "chunker" not in mapped:
        mapped["chunker"] = mapped.pop("strategy")
    if "k" in mapped and "k_values" not in mapped:
        mapped["k_values"] = _parse_k_values(mapped.pop("k"))
    if "threshold" in mapped and "min_score" not in mapped:
        mapped["min_score"] = mapped.pop("threshold")
    return mapped


def _node_from_command(
    settings: RecipeSettings,
    node_id: str,
    command: str,
    params: Mapping[str, Any],
    *,
    known_fields: set[str] | None = None,
    specific_params: Mapping[str, Any] | None = None,
) -> Any:
    normalized = command.strip().lower()
    cls = _NODE_CLASS_BY_COMMAND.get(normalized)
    if cls is None:
        raise RecipeError(
            f"unsupported recipe command/stage: {command}",
            code="config_error",
            exit_code=2,
        )

    raw_k = _cfg(settings.config, "queries.k", (1, 5, 10))
    configured_k = tuple(
        _parse_k_values(raw_k) if isinstance(raw_k, str) else raw_k
    )

    defaults: dict[str, Any] = {}
    if cls is RetrieveNode:
        raw_extensions = _cfg(settings.config, "corpus.extensions", [".rs"])
        raw_exclude = _cfg(settings.config, "corpus.exclude", [])
        defaults = {
            "provider": str(
                _cfg(settings.config, "embedding.provider", "voyage-context")
            ),
            "model": str(
                _cfg(settings.config, "embedding.model", "voyage-context-4")
            ),
            "dimensions": _cfg(settings.config, "embedding.dimensions", 1024),
            "chunker": str(_cfg(settings.config, "chunking.strategy", "cast")),
            "budget": int(_cfg(settings.config, "chunking.budget", 1400)),
            "word_budget": int(_cfg(settings.config, "chunking.word_budget", 350)),
            "word_overlap": int(
                _cfg(settings.config, "chunking.word_overlap", 100)
            ),
            "stride": int(
                _cfg(
                    settings.config,
                    "corpus.stride",
                    _cfg(settings.config, "bench.stride", 1),
                )
            ),
            "top_k": int(_cfg(settings.config, "retrieval.top_k", 10)),
            "max_files": (
                int(_cfg(settings.config, "corpus.max_files"))
                if _cfg(settings.config, "corpus.max_files") is not None
                else None
            ),
            "k_values": configured_k,
            "extensions": (
                (raw_extensions,)
                if isinstance(raw_extensions, str)
                else tuple(raw_extensions)
            ),
            "exclude": (
                (raw_exclude,)
                if isinstance(raw_exclude, str)
                else tuple(raw_exclude)
            ),
        }
    elif cls is RerankNode:
        defaults = {
            "model": str(_cfg(settings.config, "rerank.model", "rerank-3")),
            "top_k": int(_cfg(settings.config, "rerank.top_k", 20)),
        }
    elif cls is PurityNode:
        defaults = {
            "k_values": configured_k,
            "tokenizer": str(
                _cfg(settings.config, "purity.tokenizer", "tiktoken")
            ),
        }
    elif cls is GenerateNode:
        defaults = {
            "model": str(
                _cfg(settings.config, "generation.model", "gpt-5.4-mini")
            ),
            "modules": int(_cfg(settings.config, "generation.modules", 10)),
        }
    elif cls is DeciderNode:
        defaults = {
            "provider": str(
                _cfg(settings.config, "decider.provider", "perplexity")
            ),
            "model": str(
                _cfg(settings.config, "decider.model", "pplx-decider-v1.3")
            ),
            "mode": str(_cfg(settings.config, "decider.mode", "pointwise")),
            "top_k": int(_cfg(settings.config, "decider.top_k", 100)),
            "pack_size": int(_cfg(settings.config, "decider.pack_size", 25)),
            "k_values": configured_k,
        }
        min_score = _cfg(settings.config, "decider.min_score", None)
        if min_score is not None:
            defaults["min_score"] = float(min_score)
        base_url = _cfg(settings.config, "decider.base_url", None)
        if base_url:
            defaults["base_url"] = str(base_url)
        prompt_template = _cfg(settings.config, "decider.prompt_template", None)
        if prompt_template:
            defaults["prompt_template"] = str(prompt_template)

    mapped = _map_command_params(params)

    allowed = set(cls.model_fields) - {"id", "kind", "version"}
    known = allowed if known_fields is None else known_fields
    context_keys = {"repo", "questions", "out_dir"}
    if specific_params is not None:
        specific_unknown = sorted(
            set(_map_command_params(specific_params)) - allowed
        )
        if specific_unknown:
            raise RecipeError(
                f"unknown parameter(s) for recipe command '{normalized}': "
                f"{', '.join(specific_unknown)}",
                code="config_error",
                exit_code=2,
            )
    unknown = sorted(set(mapped) - known - context_keys)
    if unknown:
        raise RecipeError(
            f"unknown parameter(s) for recipe command '{normalized}': "
            f"{', '.join(unknown)}",
            code="config_error",
            exit_code=2,
        )
    filtered = {key: value for key, value in mapped.items() if key in allowed}
    merged = {**defaults, **filtered, "id": node_id}
    try:
        return cls.model_validate(merged)
    except ValueError as exc:
        raise RecipeError(
            f"invalid recipe node '{node_id}': {exc}",
            code="config_error",
            exit_code=2,
        ) from exc


def _apply_recipe_override(raw: dict[str, Any], item: str) -> None:
    if "=" not in item:
        raise RecipeError(
            f"invalid recipe override: {item}", code="usage_error", exit_code=2
        )
    dotted, raw_value = item.split("=", 1)
    try:
        value: Any = json.loads(raw_value)
    except json.JSONDecodeError:
        value = raw_value

    parts = dotted.split(".")
    cursor: Any = raw
    for part in parts[:-1]:
        if isinstance(cursor, list):
            try:
                cursor = cursor[int(part)]
            except (ValueError, IndexError) as exc:
                raise RecipeError(
                    f"invalid recipe override path: {dotted}", code="usage_error", exit_code=2
                ) from exc
        elif isinstance(cursor, dict):
            cursor = cursor.setdefault(part, {})
        else:
            raise RecipeError(
                f"invalid recipe override path: {dotted}", code="usage_error", exit_code=2
            )
    last = parts[-1]
    if isinstance(cursor, list):
        try:
            cursor[int(last)] = value
        except (ValueError, IndexError) as exc:
            raise RecipeError(
                f"invalid recipe override path: {dotted}", code="usage_error", exit_code=2
            ) from exc
    elif isinstance(cursor, dict):
        cursor[last] = value
    else:
        raise RecipeError(
            f"invalid recipe override path: {dotted}", code="usage_error", exit_code=2
        )


def _compile_recipe(
    settings: RecipeSettings,
    recipe_name: str,
    overrides: tuple[str, ...] = (),
    *,
    _seen: frozenset[str] = frozenset(),
) -> CompiledRecipe:
    if recipe_name in _seen:
        raise RecipeError(
            f"cyclic recipe inheritance involving '{recipe_name}'",
            code="config_error",
            exit_code=2,
        )
    recipes = _cfg(settings.config, "recipes", {})
    if not isinstance(recipes, dict) or recipe_name not in recipes:
        raise RecipeError(
            f"unknown recipe: {recipe_name}",
            hint="Inspect the configured recipes.",
            code="config_error",
            exit_code=2,
        )
    recipe_value = recipes[recipe_name]
    if not isinstance(recipe_value, Mapping):
        raise RecipeError(
            f"invalid recipe '{recipe_name}': expected a table",
            code="config_error",
            exit_code=2,
        )
    raw = dict(recipe_value)
    for item in overrides:
        _apply_recipe_override(raw, item)

    config_parent = settings.config_path.parent
    base_dir = (
        config_parent.resolve() if config_parent != Path("") else Path.cwd()
    )
    context_overrides = _extract_context_overrides(raw, base_dir)
    raw_params = raw.get("params")
    shared_params: dict[str, Any] = dict(raw_params) if isinstance(raw_params, Mapping) else {}

    if "command" in raw:
        node = _node_from_command(
            settings, recipe_name, str(raw["command"]), shared_params
        )
        base_name = raw.get("base")
        if base_name:
            base = _compile_recipe(
                settings, str(base_name), (), _seen=_seen | {recipe_name}
            )
            merged_context = {
                "repo": context_overrides.get("repo", base.repo),
                "questions": context_overrides.get("questions", base.questions),
                "out_dir": context_overrides.get("out_dir", base.out_dir),
            }
            terminals = base.workflow.terminal_node_ids()
            if len(terminals) != 1:
                raise RecipeError(
                    f"recipe '{recipe_name}' cannot implicitly attach to base"
                    f" '{base_name}' with {len(terminals)} terminal nodes:"
                    f" {', '.join(terminals)}.",
                    hint="Define explicit 'nodes' and 'edges' instead of 'base'.",
                    code="config_error",
                    exit_code=2,
                )
            edges = list(base.workflow.effective_edges())
            edges.append(
                WorkflowEdge(src=terminals[0], dst=node.id, slot="parent")
            )
            try:
                workflow = BenchWorkflow(
                    name=recipe_name,
                    nodes=(*base.workflow.nodes, node),
                    edges=tuple(edges),
                )
            except ValueError as exc:
                raise RecipeError(
                    f"invalid recipe '{recipe_name}': {exc}",
                    code="config_error",
                    exit_code=2,
                ) from exc
            return CompiledRecipe(workflow=workflow, **merged_context)
        return CompiledRecipe(
            workflow=BenchWorkflow(name=recipe_name, nodes=(node,)),
            **context_overrides,
        )

    if "nodes" not in raw and "stages" in raw:
        stages = raw["stages"]
        if not isinstance(stages, list) or not stages:
            raise RecipeError(
                f"invalid recipe '{recipe_name}': stages must be a non-empty list",
                code="config_error",
                exit_code=2,
            )
        stage_fields = _known_node_fields(tuple(str(stage) for stage in stages))
        counts: dict[str, int] = {}
        for stage in stages:
            name = str(stage)
            counts[name] = counts.get(name, 0) + 1
        seen: dict[str, int] = {}
        nodes = []
        for stage in stages:
            name = str(stage)
            index = seen.get(name, 0)
            seen[name] = index + 1
            node_id = name if counts[name] == 1 else f"{name}-{index + 1}"
            nodes.append(
                _node_from_command(
                    settings, node_id, name, shared_params, known_fields=stage_fields
                )
            )
        return CompiledRecipe(
            workflow=BenchWorkflow(name=recipe_name, nodes=tuple(nodes)),
            **context_overrides,
        )

    if "nodes" in raw:
        raw_nodes = raw["nodes"]
        if not isinstance(raw_nodes, list) or not raw_nodes:
            raise RecipeError(
                f"invalid recipe '{recipe_name}': nodes must be a non-empty list",
                code="config_error",
                exit_code=2,
            )
        command_fields = _known_node_fields(
            tuple(
                str(item["command"])
                for item in raw_nodes
                if isinstance(item, Mapping)
                and "command" in item
                and "kind" not in item
            )
        )
        nodes = []
        for index, item in enumerate(raw_nodes):
            if not isinstance(item, Mapping):
                raise RecipeError(
                    f"invalid recipe '{recipe_name}': node {index} is not a table",
                    code="config_error",
                    exit_code=2,
                )
            data = dict(item)
            if "command" in data and "kind" not in data:
                command = str(data.pop("command"))
                node_id = str(data.pop("id", f"{command}-{index + 1}"))
                nested = data.pop("params", {})
                specific_params = (
                    dict(nested) if isinstance(nested, Mapping) else {}
                )
                specific_params.update(
                    {
                        key: value
                        for key, value in data.items()
                        if key not in {"id", "kind", "version"}
                    }
                )
                params = {**shared_params, **specific_params}
                nodes.append(
                    _node_from_command(
                        settings,
                        node_id,
                        command,
                        params,
                        known_fields=command_fields,
                        specific_params=specific_params,
                    )
                )
                continue
            if "kind" not in data:
                raise RecipeError(
                    f"invalid recipe '{recipe_name}': node {index} needs"
                    " 'kind' or 'command'",
                    code="config_error",
                    exit_code=2,
                )
            if data["kind"] == "retrieval":
                data["kind"] = "retrieve"
            _ = data.setdefault("id", f"node-{index + 1}")
            nodes.append(data)

        edges = raw.get("edges", [])
        if not isinstance(edges, list):
            raise RecipeError(
                f"invalid recipe '{recipe_name}': edges must be a list",
                code="config_error",
                exit_code=2,
            )
        try:
            workflow = BenchWorkflow.model_validate(
                {"name": recipe_name, "nodes": nodes, "edges": edges}
            )
        except ValueError as exc:
            raise RecipeError(
                f"invalid recipe '{recipe_name}': {exc}",
                code="config_error",
                exit_code=2,
            ) from exc
        return CompiledRecipe(workflow=workflow, **context_overrides)

    raise RecipeError(
        f"invalid recipe '{recipe_name}': expected command, stages, or nodes",
        code="config_error",
        exit_code=2,
    )



def compile_recipe(
    config: dict[str, Any], config_path: Path, recipe_name: str,
    overrides: tuple[str, ...] = (),
) -> CompiledRecipe:
    """Compile a recipe using configuration data, independently of the CLI."""
    return _compile_recipe(RecipeSettings(config=config, config_path=config_path), recipe_name, overrides)
