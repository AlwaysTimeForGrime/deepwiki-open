"""Typed stage context, manifests, write claims, and results."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from ..graph.changes import Op
from ..scip.index import ScipIndex


@dataclass(frozen=True, slots=True)
class StageContext:
    """Model-owned inputs available to graph-native stages."""

    root: Path
    scip: ScipIndex | None = None

    def __post_init__(self) -> None:
        root = self.root
        if not isinstance(root, Path):
            root = Path(root)
        # One root-resolution rule: stage callers always see an absolute,
        # normalized path so no stage re-derives it (legacy ``REPO / root``
        # interpretation stays at the CLI/composition boundary).
        object.__setattr__(self, "root", root.resolve())


@dataclass(frozen=True, slots=True)
class WriteClaim:
    """Declared ownership of graph facts a stage may write."""

    kind: Literal["prop", "node", "edge"]
    targets: frozenset[str]
    prop: str | None = None

    def __post_init__(self) -> None:
        targets = self.targets
        if isinstance(targets, str):
            targets = frozenset({targets})
        else:
            targets = frozenset(targets)
        object.__setattr__(self, "targets", targets)
        if self.kind not in {"prop", "node", "edge"}:
            raise ValueError(f"unknown write claim kind: {self.kind!r}")
        if self.kind == "prop" and self.prop is None:
            raise ValueError("property write claims require a property name")
        if self.kind != "prop" and self.prop is not None:
            raise ValueError("only property write claims take a property name")

    @classmethod
    def for_prop(cls, labels: Iterable[str] | str, prop: str) -> "WriteClaim":
        if isinstance(labels, str):
            targets = frozenset({labels})
        else:
            targets = frozenset(labels)
        return cls("prop", targets, prop)

    @classmethod
    def for_node(cls, label: str) -> "WriteClaim":
        return cls("node", frozenset({label}))

    @classmethod
    def for_edge(cls, edge_type: str) -> "WriteClaim":
        return cls("edge", frozenset({edge_type}))

    def conflicts_with(self, other: "WriteClaim") -> bool:
        """Whether two write claims can touch the same graph fact."""
        if self.kind == "prop" and other.kind == "prop":
            return bool(self.targets & other.targets) and self.prop == other.prop
        if self.kind == "node" and other.kind == "node":
            return bool(self.targets & other.targets)
        if self.kind == "edge" and other.kind == "edge":
            return bool(self.targets & other.targets)
        if {self.kind, other.kind} == {"prop", "node"}:
            prop_claim, node_claim = (
                (self, other) if self.kind == "prop" else (other, self)
            )
            return bool(prop_claim.targets & node_claim.targets)
        return False


@dataclass(frozen=True, slots=True)
class StageManifest:
    """Declared dependencies, outputs, write ownership, and metadata keys."""

    name: str
    needs: frozenset[str] = frozenset()
    produces: frozenset[str] = frozenset()
    writes: frozenset[WriteClaim] = frozenset()
    meta_keys: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        object.__setattr__(self, "needs", frozenset(self.needs))
        object.__setattr__(self, "produces", frozenset(self.produces))
        object.__setattr__(self, "meta_keys", frozenset(self.meta_keys))
        normalized_writes: list[WriteClaim] = []
        for claim in self.writes:
            if isinstance(claim, WriteClaim):
                normalized_writes.append(claim)
                continue
            if isinstance(claim, tuple) and len(claim) >= 2:
                kind = claim[0]
                targets = claim[1]
                prop = claim[2] if len(claim) > 2 else None
                normalized_writes.append(WriteClaim(kind, targets, prop))
                continue
            raise TypeError(f"unsupported write claim: {claim!r}")
        object.__setattr__(self, "writes", frozenset(normalized_writes))

    @classmethod
    def sequence(cls, name: str, children: Sequence["StageManifest"]) -> "StageManifest":
        return rollup_manifests(name, children, mode="sequence")

    @classmethod
    def parallel(cls, name: str, children: Sequence["StageManifest"]) -> "StageManifest":
        return rollup_manifests(name, children, mode="parallel")


@dataclass(frozen=True, slots=True)
class StageResult:
    """Graph changes and declared metadata produced by one stage run."""

    ops: tuple[Op, ...] = ()
    meta: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "ops", tuple(self.ops))
        object.__setattr__(self, "meta", dict(self.meta))


def validate_metadata_owners(manifests: Sequence[StageManifest]) -> None:
    """Reject duplicate declared metadata ownership within one run/group."""
    owners: dict[str, str] = {}
    for manifest in manifests:
        for key in manifest.meta_keys:
            previous = owners.get(key)
            if previous is not None:
                raise ValueError(
                    f"duplicate metadata ownership for {key!r}: "
                    f"{previous} and {manifest.name}"
                )
            owners[key] = manifest.name


def rollup_manifests(
    name: str,
    children: Sequence[StageManifest],
    mode: Literal["sequence", "parallel"],
) -> StageManifest:
    """Compute a group manifest from ordered or parallel children."""
    if mode not in {"sequence", "parallel"}:
        raise ValueError(f"unknown manifest rollup mode: {mode!r}")
    children = tuple(children)
    validate_metadata_owners(children)
    produces = frozenset().union(*(child.produces for child in children))
    writes = frozenset().union(*(child.writes for child in children))
    meta_keys = frozenset().union(*(child.meta_keys for child in children))
    if mode == "parallel":
        needs = frozenset().union(*(child.needs for child in children))
    else:
        required: set[str] = set()
        provided: set[str] = set()
        for child in children:
            required.update(child.needs - provided)
            provided.update(child.produces)
        needs = frozenset(required)
    return StageManifest(
        name=name,
        needs=needs,
        produces=produces,
        writes=writes,
        meta_keys=meta_keys,
    )


# Friendly aliases for callers that name group composition by direction.
rollup_manifest = rollup_manifests
rollup = rollup_manifests


def sequence_manifest(name: str, children: Sequence[StageManifest]) -> StageManifest:
    return rollup_manifests(name, children, mode="sequence")


def parallel_manifest(name: str, children: Sequence[StageManifest]) -> StageManifest:
    return rollup_manifests(name, children, mode="parallel")
