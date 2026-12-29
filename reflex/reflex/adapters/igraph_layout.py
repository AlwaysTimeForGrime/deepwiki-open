"""Deterministic, component-wise igraph layout for the Reflex layout command."""

import random
from collections.abc import Sequence
from math import sqrt

import igraph

from ..model.graph.layout import Point
from ..model.graph.records import NodeKey
from ..ports.pipeline.layout import LayoutResult

_SEED = 42
_MAXITER = 400
_COOLEXP = 3.5
_AREA_SCALE = 16.0
_GAP = 1.0


def compute_layout(
    vertex_count: int,
    edges: Sequence[tuple[int, int]],
    keys: Sequence[NodeKey] | None = None,
) -> LayoutResult:
    graph = igraph.Graph(n=vertex_count, edges=list(edges), directed=False)
    graph.vs["layout_index"] = list(range(vertex_count))
    groups: dict[int, list[int]] = {}
    for index, component in enumerate(graph.connected_components().membership):
        groups.setdefault(component, []).append(index)
    components = sorted(groups.values(), key=min)
    boxes: list[tuple[list[int], list[Point], float, float]] = []
    igraph.set_random_number_generator(random.Random(_SEED))
    try:
        for vertices in components:
            if len(vertices) == 1:
                boxes.append((vertices, [(0.0, 0.0)], _GAP, _GAP))
                continue
            component = graph.induced_subgraph(vertices)
            order: list[int] = component.vs["layout_index"]
            n = len(vertices)
            coords: list[list[float]] = component.layout_lgl(
                maxiter=_MAXITER,
                coolexp=_COOLEXP,
                area=_AREA_SCALE * n * n,
                root=order.index(min(vertices)),
            ).coords
            left = min(x for x, _ in coords)
            bottom = min(y for _, y in coords)
            points = [(x - left, y - bottom) for x, y in coords]
            width = max(x for x, _ in points) + _GAP
            height = max(y for _, y in points) + _GAP
            boxes.append((order, points, width, height))
    finally:
        igraph.set_random_number_generator(random)

    row_width = max(
        max((width for _, _, width, _ in boxes), default=0.0),
        sqrt(sum(width * height for _, _, width, height in boxes)),
    )
    packed: list[Point] = [(0.0, 0.0)] * vertex_count
    x_offset = y_offset = row_height = 0.0
    for vertices, points, width, height in boxes:
        if x_offset and x_offset + width > row_width:
            x_offset = 0.0
            y_offset += row_height
            row_height = 0.0
        for index, (x, y) in zip(vertices, points, strict=True):
            packed[index] = (x_offset + x, y_offset + y)
        x_offset += width
        row_height = max(row_height, height)

    return LayoutResult(packed, {
        "algorithm": "lgl",
        "igraph_version": igraph.__version__,
        "maxiter": _MAXITER,
        "coolexp": _COOLEXP,
        "area_scale": _AREA_SCALE,
        "seed": _SEED,
        "component_root": "minimum-node-key",
        "packing_version": "shelves-v1",
        "packing_gap": _GAP,
    })


# ---------------------------------------------------------------------------
# Hierarchical layout: container skeleton + per-File leaf clusters.
#
# Repository/Module/File/ReflexRevision nodes form the skeleton and are laid
# out together, so containers spread by their mutual edges. Every other node
# is assigned to the File whose path appears in its NodeKey and clustered in
# a disk centered on that File's pin; nodes with no File parent (externals,
# evidence) form a residual island. A disk-repulsion pass keeps leaf clusters
# from overlapping. Requires node keys — falls back to flat LGL without them.
# ---------------------------------------------------------------------------

_SKELETON_LABELS = frozenset({"Repository", "Module", "File", "ReflexRevision"})
_STUB_SUFFIX = "_pb2.pyi"
_PIN_MARGIN = 120.0
_LEAF_RADIUS_BASE = 6.0
_LEAF_RADIUS_K = 1.6
_DISK_PASSES = 400
_DISK_STEP = 1.0
_DISK_MARGIN = 2.5
_RESIDUAL_GAP = 40.0
# Residual island is stretched wide, then bent into a shallow arc: LGL emits
# a squarish blob whose cross-edges all converge like tractor beams, and a
# plain ellipse just becomes a flatter brick. The parabolic droop gives the
# band curved edges so it reads as a loose shelf of externals.
_RESIDUAL_SX = 1.6
_RESIDUAL_SY = 0.7
_RESIDUAL_ARC = 0.45
# Skeleton solver: "lgl" (default) or "fr". The skeleton is only ~600 nodes,
# so Fruchterman-Reingold is affordable and separates module continents more
# cleanly than LGL's grid approximation.
_SKELETON_SOLVER = "fr"
_FR_NITER = 1500
# File->File IMPORTS edges are the continent-maker edges: files in the same
# directory attract ~15x harder than distant ones, so subsystems clump into
# archipelagos instead of one uniform disc.
_IMPORT_SAME_DIR_W = 15.0
_IMPORT_DISTANT_W = 0.05
# CONTAINS edges only hold the Module/File tree together — leaf disks are
# already glued in Tier 2, so full spring tension just tethers continents
# back toward the repo root.
_CONTAINS_W = 0.4


def _lgl_coords(
    vertices: list[int],
    edges: list[tuple[int, int]],
) -> list[tuple[float, float]]:
    """LGL on the subgraph induced by ``vertices``; edges use global ids."""
    n = len(vertices)
    if n == 1:
        return [(0.0, 0.0)]
    pos = {v: i for i, v in enumerate(vertices)}
    local_edges = [(pos[a], pos[b]) for a, b in edges if a in pos and b in pos]
    comp = igraph.Graph(n=n, edges=local_edges, directed=False)
    res = comp.layout_lgl(
        maxiter=_MAXITER,
        coolexp=_COOLEXP,
        area=_AREA_SCALE * n * n,
        root=pos[min(vertices)],
    )
    return [tuple(p) for p in res.coords]


def _fr_coords(
    vertices: list[int],
    edges: list[tuple[int, int]],
    weights: list[float] | None = None,
) -> list[tuple[float, float]]:
    """Fruchterman-Reingold on the subgraph induced by ``vertices``."""
    n = len(vertices)
    if n == 1:
        return [(0.0, 0.0)]
    pos = {v: i for i, v in enumerate(vertices)}
    local_edges = [(pos[a], pos[b]) for a, b in edges if a in pos and b in pos]
    local_weights = (
        [weights[i] for i, (a, b) in enumerate(edges) if a in pos and b in pos]
        if weights is not None
        else None
    )
    comp = igraph.Graph(n=n, edges=local_edges, directed=False)
    res = comp.layout_fruchterman_reingold(
        niter=_FR_NITER, weights=local_weights
    )
    return [tuple(p) for p in res.coords]


def _dirs(key: NodeKey) -> list[str]:
    """Directory components of a File node's path key part."""
    path = next((p for p in key[1:] if isinstance(p, str) and "/" in p), "")
    return [part for part in path.replace("\\", "/").rsplit("/", 1)[0].split("/") if part]


def _import_weight(a: NodeKey, b: NodeKey) -> float:
    """Attraction weight for a File->File edge by shared directory depth."""
    da, db = _dirs(a), _dirs(b)
    common = 0
    for x, y in zip(da, db, strict=False):
        if x != y:
            break
        common += 1
    if da == db:
        return _IMPORT_SAME_DIR_W
    depth = max(len(da), len(db), 1)
    ratio = common / depth
    return max(_IMPORT_DISTANT_W, 3.0 * ratio * ratio)


def _normalize_disk(
    points: list[tuple[float, float]], radius: float
) -> list[tuple[float, float]]:
    """Center points on their centroid and scale the max radius to ``radius``."""
    if not points:
        return points
    cx = sum(x for x, _ in points) / len(points)
    cy = sum(y for _, y in points) / len(points)
    max_r = max((x - cx) ** 2 + (y - cy) ** 2 for x, y in points) ** 0.5
    scale = radius / max_r if max_r > 0 else 0.0
    return [((x - cx) * scale, (y - cy) * scale) for x, y in points]


def compute_hierarchical_layout(
    vertex_count: int,
    edges: Sequence[tuple[int, int]],
    keys: Sequence[NodeKey] | None = None,
) -> LayoutResult:
    if keys is None or len(keys) != vertex_count:
        return compute_layout(vertex_count, edges)

    labels = [k[0] if k else "" for k in keys]

    # Generated protobuf stubs carry hundreds of DECLARES edges but no real
    # code structure; they join the residual island instead of the skeleton.
    stubs = {
        i
        for i, k in enumerate(keys)
        if labels[i] == "File"
        and any(isinstance(part, str) and part.endswith(_STUB_SUFFIX) for part in k)
    }
    skeleton = [
        label in _SKELETON_LABELS and i not in stubs for i, label in enumerate(labels)
    ]

    # File path -> vertex index; leaf -> owning File vertex via shared path.
    file_by_path = {
        k[1]: i
        for i, k in enumerate(keys)
        if labels[i] == "File" and i not in stubs and len(k) > 1
    }
    leaf_file = [-1] * vertex_count
    members: dict[int, list[int]] = {}
    residual: list[int] = []
    for i, k in enumerate(keys):
        if skeleton[i]:
            continue
        owner = -1
        for part in k:
            if isinstance(part, str) and part in file_by_path:
                owner = file_by_path[part]
                break
        if owner >= 0:
            members.setdefault(owner, []).append(i)
            leaf_file[i] = owner
        else:
            residual.append(i)

    edge_list = [tuple(e) for e in edges]
    skel_vertices = [i for i in range(vertex_count) if skeleton[i]]
    skel_edges = [(a, b) for a, b in edge_list if skeleton[a] and skeleton[b]]
    # File->File edges (IMPORTS) get directory-proximity weights; CONTAINS
    # edges stay weak so the import clusters can drift into continents.
    skel_weights = [
        _import_weight(keys[a], keys[b])
        if labels[a] == "File" and labels[b] == "File"
        else _CONTAINS_W
        for a, b in skel_edges
    ]

    igraph.set_random_number_generator(random.Random(_SEED))
    try:
        if _SKELETON_SOLVER == "fr":
            skel_coords = _fr_coords(skel_vertices, skel_edges, skel_weights)
        else:
            skel_coords = _lgl_coords(skel_vertices, skel_edges)
        coords: list[tuple[float, float] | None] = [None] * vertex_count
        for v, p in zip(skel_vertices, skel_coords, strict=True):
            coords[v] = p

        # Per-File leaf clusters, normalized into disks around each File pin.
        file_radii: dict[int, float] = {}
        file_disks: dict[int, list[tuple[float, float]]] = {}
        for f, mem in members.items():
            intra = [
                (a, b) for a, b in edge_list if leaf_file[a] == f and leaf_file[b] == f
            ]
            radius = _LEAF_RADIUS_BASE + _LEAF_RADIUS_K * sqrt(len(mem))
            file_radii[f] = radius
            raw = _lgl_coords(mem, intra) if len(mem) > 1 else [(0.0, 0.0)] * len(mem)
            file_disks[f] = _normalize_disk(raw, radius)

        # Disk-repulsion pass on File centers so leaf clusters cannot overlap.
        file_ids = sorted(file_radii)
        centers = {f: [coord[0], coord[1]] for f in file_ids if (coord := coords[f]) is not None}
        placed = [f for f in file_ids if f in centers]
        for _ in range(_DISK_PASSES):
            moved = False
            for x in range(len(placed)):
                for y in range(x + 1, len(placed)):
                    a, b = placed[x], placed[y]
                    ax, ay = centers[a]
                    bx, by = centers[b]
                    dx, dy = bx - ax, by - ay
                    dist = (dx * dx + dy * dy) ** 0.5
                    need = (file_radii[a] + file_radii[b]) * _DISK_MARGIN
                    if 0 < dist < need:
                        push = (need - dist) * _DISK_STEP / 2
                        ux, uy = (dx / dist, dy / dist) if dist else (1.0, 0.0)
                        centers[a] = [ax - ux * push, ay - uy * push]
                        centers[b] = [bx + ux * push, by + uy * push]
                        moved = True
            if not moved:
                break
        for f, c in centers.items():
            coords[f] = (c[0], c[1])

        # Translate each disk onto its (possibly repelled) File center.
        for f, disk in file_disks.items():
            center = coords[f]
            assert center is not None
            fx, fy = center
            for v, (dx, dy) in zip(members[f], disk, strict=True):
                coords[v] = (fx + dx, fy + dy)

        # Residual island (externals etc.) to the right of the skeleton.
        if residual:
            res_set = set(residual)
            res_edges = [
                (a, b) for a, b in edge_list if a in res_set and b in res_set
            ]
            raw = _lgl_coords(residual, res_edges)
            radius = _LEAF_RADIUS_BASE + _LEAF_RADIUS_K * sqrt(len(residual))
            disk = []
            for dx, dy in _normalize_disk(raw, radius):
                u = dx / radius if radius else 0.0
                disk.append(
                    (dx * _RESIDUAL_SX, dy * _RESIDUAL_SY + _RESIDUAL_ARC * radius * u * u)
                )
            xs = [p[0] for p in coords if p]
            ys = [p[1] for p in coords if p]
            ox = (max(xs) if xs else 0.0) + radius * _RESIDUAL_SX + _RESIDUAL_GAP
            oy = (sum(ys) / len(ys)) if ys else 0.0
            for v, (dx, dy) in zip(residual, disk, strict=True):
                coords[v] = (ox + dx, oy + dy)

        # Pin the stamp node outside the cluster bbox: it carries no edges,
        # so it is a landmark, not a participant. Repository stays in the
        # skeleton — its CONTAINS edges make it a structural hub.
        revisions = [i for i, label in enumerate(labels) if label == "ReflexRevision"]
        if revisions:
            rev_set = set(revisions)
            others = [p for i, p in enumerate(coords) if p and i not in rev_set]
            if others:
                xs = [p[0] for p in others]
                ys = [p[1] for p in others]
                pin = (min(xs) - _PIN_MARGIN, max(ys) + _PIN_MARGIN)
                for v in revisions:
                    coords[v] = pin
    finally:
        igraph.set_random_number_generator(random)

    packed = [p if p is not None else (0.0, 0.0) for p in coords]
    return LayoutResult(packed, {
        "algorithm": "lgl-hierarchical",
        "skeleton_solver": _SKELETON_SOLVER,
        "import_same_dir_w": _IMPORT_SAME_DIR_W,
        "contains_w": _CONTAINS_W,
        "fr_niter": _FR_NITER,
        "igraph_version": igraph.__version__,
        "maxiter": _MAXITER,
        "coolexp": _COOLEXP,
        "area_scale": _AREA_SCALE,
        "seed": _SEED,
        "leaf_radius_base": _LEAF_RADIUS_BASE,
        "leaf_radius_k": _LEAF_RADIUS_K,
        "disk_passes": _DISK_PASSES,
        "disk_margin": _DISK_MARGIN,
        "skeleton_nodes": len(skel_vertices),
        "clustered_nodes": sum(len(m) for m in members.values()),
        "residual_nodes": len(residual),
        "stub_nodes": len(stubs),
        "residual_sx": _RESIDUAL_SX,
        "residual_sy": _RESIDUAL_SY,
        "residual_arc": _RESIDUAL_ARC,
    })


__all__ = ["compute_hierarchical_layout", "compute_layout"]
