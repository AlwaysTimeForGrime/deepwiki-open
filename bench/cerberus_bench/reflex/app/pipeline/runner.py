"""Sequential and parallel graph-stage runners."""

from __future__ import annotations

import time
from collections.abc import Iterable, Sequence
from concurrent.futures import ThreadPoolExecutor

from cerberus_bench.reflex.model.graph.changes import (
    DeleteEdges,
    DeleteNode,
    RemoveProp,
    SetProp,
    UpsertEdge,
    UpsertNode,
)
from cerberus_bench.reflex.model.pipeline.stage import (
    StageContext,
    StageManifest,
    StageResult,
    validate_metadata_owners,
)
from cerberus_bench.reflex.ports.pipeline.stage import Stage

from .working_graph import GraphView

SEED_ARTIFACTS = frozenset({"seed", "scip_index"})


def _effective_available(
    context: StageContext, available: frozenset[str]
) -> frozenset[str]:
    """Availability as the context can actually satisfy it.

    ``scip_index`` is a context input, not a graph artifact: it is only
    available when the stage context carries a decoded SCIP index, so a
    missing index is rejected by the dependency check before any stage
    runs instead of surfacing inside the stage.
    """
    if context.scip is not None:
        return available
    return frozenset(name for name in available if name != "scip_index")


def validate_parallel_manifests(
    manifests: Sequence[StageManifest],
    available: frozenset[str],
) -> None:
    """Reject dependency/write conflicts before a parallel batch starts."""
    validate_metadata_owners(manifests)
    for manifest in manifests:
        siblings = frozenset().union(
            *(other.produces for other in manifests if other is not manifest)
        )
        intra = manifest.needs & siblings
        if intra:
            raise ValueError(
                f"{manifest.name}: in-batch dependency on {sorted(intra)}"
            )
        missing = manifest.needs - available
        if missing:
            raise ValueError(f"{manifest.name}: missing inputs {sorted(missing)}")
    for index, first in enumerate(manifests):
        for second in manifests[index + 1 :]:
            for left in first.writes:
                for right in second.writes:
                    if left.conflicts_with(right):
                        raise ValueError(
                            f"batch conflict: {first.name} and {second.name} "
                            f"both write {left} ~ {right}"
                        )


def validate_stage_result(stage: Stage, result: StageResult) -> None:
    """Ensure a stage result only emits declared metadata keys."""
    declared = stage.manifest.meta_keys
    undeclared = set(result.meta) - declared
    if undeclared:
        raise ValueError(
            f"{stage.manifest.name}: undeclared metadata keys "
            f"{sorted(undeclared)}"
        )


def _merge_metadata(
    graph: GraphView,
    stage: Stage,
    result: StageResult,
    emitted_owners: dict[str, str],
) -> None:
    for key, value in result.meta.items():
        previous = emitted_owners.get(key)
        if previous is not None and previous != stage.manifest.name:
            raise ValueError(
                f"duplicate metadata ownership for {key!r}: "
                f"{previous} and {stage.manifest.name}"
            )
        emitted_owners[key] = stage.manifest.name
        graph.meta[key] = value


def run_sequential(
    graph: GraphView,
    stages: Iterable[Stage] | Sequence[Stage],
    context: StageContext,
    *,
    available: frozenset[str] = SEED_ARTIFACTS,
) -> tuple[GraphView, dict[str, float]]:
    """Run stages in order; each stage sees the prior stage's applied changes."""
    stage_list = list(stages)
    manifests = [stage.manifest for stage in stage_list]
    validate_metadata_owners(manifests)
    available_set = set(_effective_available(context, available))
    emitted_owners: dict[str, str] = {}
    current = graph
    timings: dict[str, float] = {}
    for stage in stage_list:
        manifest = stage.manifest
        missing = manifest.needs - available_set
        if missing:
            raise ValueError(
                f"{manifest.name}: missing inputs {sorted(missing)}"
            )
        started = time.perf_counter()
        result = stage.run(current, context)
        validate_stage_result(stage, result)
        timings[manifest.name] = time.perf_counter() - started
        candidate = current.apply(*result.ops)
        _merge_metadata(candidate, stage, result, emitted_owners)
        current = candidate
        available_set.update(manifest.produces)
    return current, timings


def _validate_parallel_deletes(
    stages: Sequence[Stage],
    results: Sequence[tuple[StageResult, float]],
) -> None:
    """Reject detach-delete results that overlap a sibling's writes.

    ``DeleteNode`` removes every incident edge, which write claims cannot
    express. A parallel member that upserts the node, sets its properties, or
    writes an incident edge would make the composed result depend on member
    order, so the batch is rejected before any member's ops are applied.
    Pure removals (``DeleteNode``/``DeleteEdges``) commute with the delete.
    """
    for index, (stage, (result, _elapsed)) in enumerate(
        zip(stages, results, strict=True)
    ):
        deleted = {op.key for op in result.ops if isinstance(op, DeleteNode)}
        if not deleted:
            continue
        for other_index, (other, (other_result, _)) in enumerate(
            zip(stages, results, strict=True)
        ):
            if other_index == index:
                continue
            for op in other_result.ops:
                if isinstance(op, (DeleteNode, DeleteEdges)):
                    continue
                conflict = (
                    isinstance(op, UpsertNode)
                    and op.key in deleted
                    or isinstance(op, (SetProp, RemoveProp))
                    and op.node in deleted
                    or isinstance(op, UpsertEdge)
                    and (op.start in deleted or op.end in deleted)
                )
                if conflict:
                    raise ValueError(
                        f"{stage.manifest.name}: DeleteNode conflicts with "
                        f"{other.manifest.name} op {op!r} in parallel batch"
                    )


def run_parallel(
    graph: GraphView,
    stages: Iterable[Stage] | Sequence[Stage],
    context: StageContext,
    *,
    available: frozenset[str] = SEED_ARTIFACTS,
) -> tuple[GraphView, dict[str, float]]:
    """Run members against the same input and compose after all succeed."""
    stage_list = list(stages)
    manifests = [stage.manifest for stage in stage_list]
    validate_parallel_manifests(manifests, _effective_available(context, available))
    timings: dict[str, float] = {}
    if not stage_list:
        return graph, timings

    if len(stage_list) > 1:
        # Workers share the same immutable inputs and never race to replay ops.
        graph.materialize()

    def run_one(stage: Stage) -> tuple[StageResult, float]:
        started = time.perf_counter()
        result = stage.run(graph, context)
        return result, time.perf_counter() - started

    with ThreadPoolExecutor(max_workers=len(stage_list)) as pool:
        futures = [pool.submit(run_one, stage) for stage in stage_list]
        results = [future.result() for future in futures]

    # Validate every candidate result before applying any of them.
    for stage, (result, elapsed) in zip(stage_list, results, strict=True):
        validate_stage_result(stage, result)
        timings[stage.manifest.name] = elapsed
    _validate_parallel_deletes(stage_list, results)

    composed = graph
    emitted_owners: dict[str, str] = {}
    for stage, (result, _elapsed) in zip(stage_list, results, strict=True):
        candidate = composed.apply(*result.ops)
        _merge_metadata(candidate, stage, result, emitted_owners)
        composed = candidate
    return composed, timings


def run_batches(
    graph: GraphView,
    batches: Sequence[Sequence[Stage]],
    context: StageContext,
    *,
    parallel: frozenset[int] = frozenset(),
    available: frozenset[str] = SEED_ARTIFACTS,
) -> tuple[GraphView, dict[str, float]]:
    """Run stage batches in order with runner-owned availability handoff.

    Each batch sees every artifact produced by earlier batches' manifests —
    callers declare batches and which run in parallel, never reconstruct
    the ``available`` set themselves. ``parallel`` holds the indexes of
    batches to run through ``run_parallel``; all others run sequentially.

    Metadata ownership is validated across every batch up front: one owner
    per run, so a later batch cannot silently overwrite a key an earlier
    stage declared.
    """
    validate_metadata_owners(
        [stage.manifest for batch in batches for stage in batch]
    )
    current = graph
    timings: dict[str, float] = {}
    avail = set(_effective_available(context, available))
    for index, batch in enumerate(batches):
        stages = list(batch)
        if not stages:
            continue
        runner = run_parallel if index in parallel else run_sequential
        current, batch_timings = runner(
            current, stages, context, available=frozenset(avail)
        )
        timings.update(batch_timings)
        avail.update(
            produced
            for stage in stages
            for produced in stage.manifest.produces
        )
    return current, timings


def apply_result(graph: GraphView, stage: Stage, result: StageResult) -> GraphView:
    """Apply one validated stage result to a view (compatibility helper)."""
    validate_stage_result(stage, result)
    out = graph.apply(*result.ops)
    _merge_metadata(out, stage, result, {})
    return out


__all__ = [
    "SEED_ARTIFACTS",
    "apply_result",
    "run_batches",
    "run_parallel",
    "run_sequential",
    "validate_parallel_manifests",
    "validate_stage_result",
]
