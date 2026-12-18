"""L3 surface-distance comparison: rigid alignment + bidirectional distances.

The two tessellated prototypes are compared independently of their local
frames.  Principal inertia axes propose candidate rotations (24 signed axis
permutations, handedness fixed); when the principal moments are degenerate the
rotationally arbitrary subspace is searched explicitly (a full SO(3) search for
fully isotropic shapes such as cubes and spheres, an axis-angle sweep about the
non-degenerate principal axis for cylinders, discs, ...).  Candidates are
scored with a symmetric surface-sample Chamfer distance, then the winning pose
is refined against exact point-to-face distances (sampled maximum / Hausdorff)
with a small batch coordinate descent.  Distances are finally measured from
query points (all mesh vertices + area-weighted surface samples) to the *other*
triangle mesh exactly (point-to-triangle distance, accelerated by a BVH over
triangle AABBs, seeded by a cKDTree over triangle centroids).  Exact
point-to-triangle distance avoids both the sampling-density bias of naive
point-to-point Hausdorff and the fragility of B-Rep booleans.

All random sampling in this module seeds base and head independently from the
same stream, so swapping the two prototypes produces the transposed alignment
and exchanged directional Hausdorff/Chamfer values (within floating point
round-off).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from itertools import permutations, product

import numpy as np
from scipy.spatial import cKDTree

from ..models import IngestError, Prototype
from ..policy.config import Policy
from .meshing import TriMesh, mesh_for_prototype, sample_surface_points


_ALIGN_SEED = 0
_DIST_SEED = 12345
_REF_VERTICES = 48
_REF_EXTRA = 24
_MOMENT_REL_EPS = 1e-3
_EMPTY_I64 = np.zeros(0, dtype=np.int64)


# ---------------------------------------------------------------------------
# Vectorised point-to-triangle distance (Ericson, Real-Time Collision Detection)
# ---------------------------------------------------------------------------
def _closest_point_on_triangles(p: np.ndarray, a: np.ndarray, b: np.ndarray, c: np.ndarray) -> np.ndarray:
    """Closest point on triangles (a,b,c) for query points p; all arrays (k,3)."""
    ab = b - a
    ac = c - a
    ap = p - a
    d1 = np.einsum("ij,ij->i", ab, ap)
    d2 = np.einsum("ij,ij->i", ac, ap)
    bp = p - b
    d3 = np.einsum("ij,ij->i", ab, bp)
    d4 = np.einsum("ij,ij->i", ac, bp)
    cp = p - c
    d5 = np.einsum("ij,ij->i", ab, cp)
    d6 = np.einsum("ij,ij->i", ac, cp)

    vc = d1 * d4 - d3 * d2
    vb = d5 * d2 - d1 * d6
    va = d3 * d6 - d5 * d4
    denom = va + vb + vc
    with np.errstate(divide="ignore", invalid="ignore"):
        v = vb / denom
        w = vc / denom
        u = 1.0 - v - w
    closest = u[:, None] * a + v[:, None] * b + w[:, None] * c
    bad = ~np.isfinite(closest).all(axis=1) | (np.abs(denom) < 1e-30)
    if np.any(bad):
        closest[bad] = a[bad]

    # Edge AB / AC / BC (np.where evaluates both branches, so silence the
    # divide-by-zero warnings that degenerate triangles legitimately trigger).
    with np.errstate(divide="ignore", invalid="ignore"):
        mask = (vc <= 0.0) & (d1 >= 0.0) & (d3 <= 0.0)
        if np.any(mask):
            denom_ab = d1[mask] - d3[mask]
            t = np.where(np.abs(denom_ab) > 1e-30, d1[mask] / denom_ab, 0.0)
            closest[mask] = a[mask] + t[:, None] * ab[mask]
        mask = (vb <= 0.0) & (d2 >= 0.0) & (d6 <= 0.0)
        if np.any(mask):
            denom_ac = d2[mask] - d6[mask]
            t = np.where(np.abs(denom_ac) > 1e-30, d2[mask] / denom_ac, 0.0)
            closest[mask] = a[mask] + t[:, None] * ac[mask]
        mask = (va <= 0.0) & ((d4 - d3) >= 0.0) & ((d5 - d6) >= 0.0)
        if np.any(mask):
            denom_bc = (d4[mask] - d3[mask]) + (d5[mask] - d6[mask])
            t = np.where(np.abs(denom_bc) > 1e-30, (d4[mask] - d3[mask]) / denom_bc, 0.0)
            closest[mask] = b[mask] + t[:, None] * (c[mask] - b[mask])
    # Vertex A
    mask = (d1 <= 0.0) & (d2 <= 0.0)
    if np.any(mask):
        closest[mask] = a[mask]
    # Vertex B
    mask = (d3 >= 0.0) & (d4 <= d3)
    if np.any(mask):
        closest[mask] = b[mask]
    # Vertex C
    mask = (d6 >= 0.0) & (d5 <= d6)
    if np.any(mask):
        closest[mask] = c[mask]
    return closest


def _aabb_distance(pts: np.ndarray, lo: np.ndarray, hi: np.ndarray) -> np.ndarray:
    """Euclidean distance from each point to its axis-aligned box (0 inside)."""
    out = np.maximum(np.maximum(lo - pts, 0.0), np.maximum(pts - hi, 0.0))
    return np.sqrt(np.einsum("ij,ij->i", out, out))


class TriangleDistanceQuery:
    """Exact distance from arbitrary query points to a triangle mesh.

    Triangles are organised in a binary BVH (median split on the longest
    centroid axis).  Each query point keeps a current best distance seeded by
    the nearest triangle centroid, and the tree is traversed breadth-first:
    nodes whose AABB lower bound exceeds the point's best distance are pruned,
    leaves evaluate their triangles exactly.  This returns the exact
    point-to-triangle-mesh distance (no sampling approximation) and handles
    flat faces with a handful of huge triangles gracefully, because the AABB
    of a planar patch is razor-thin and prunes almost everything.

    Performance notes:
    * all triangles in one leaf are evaluated in a single vectorised call
      (one point-to-triangle call per leaf group instead of one per slot);
    * the point set is processed in chunks so GC/memory stay bounded;
    * ``distance_many(..., stop_above=bound)`` aborts as soon as a chunk's
      maximum distance exceeds ``bound`` and fills the remaining points with
      ``+inf``.  Callers that only need to know "is some distance > bound"
      (alignment candidate rejection) save most of the work; callers that need
      exact values omit the argument.
    """

    LEAF_SIZE = 4

    def __init__(self, mesh: TriMesh):
        self.mesh = mesh
        if mesh.triangle_count == 0:
            raise IngestError("cannot query distances on a mesh with no triangles")
        self.a, self.b, self.c = mesh.triangle_vertices()
        m = int(self.a.shape[0])
        vmin = np.minimum(np.minimum(self.a, self.b), self.c)
        vmax = np.maximum(np.maximum(self.a, self.b), self.c)
        cent = (self.a + self.b + self.c) / 3.0

        node_lo: list[np.ndarray] = []
        node_hi: list[np.ndarray] = []
        left: list[int] = []
        right: list[int] = []
        leaf_tri: list[list[int]] = []
        leaf_count: list[int] = []

        def build(indices: np.ndarray) -> int:
            node = len(node_lo)
            node_lo.append(vmin[indices].min(axis=0))
            node_hi.append(vmax[indices].max(axis=0))
            left.append(-1)
            right.append(-1)
            leaf_tri.append([])
            leaf_count.append(0)
            if indices.size <= self.LEAF_SIZE:
                leaf_tri[node] = indices.tolist()
                leaf_count[node] = int(indices.size)
                return node
            extents = cent[indices].max(axis=0) - cent[indices].min(axis=0)
            axis = int(np.argmax(extents))
            sub = indices[np.argsort(cent[indices, axis], kind="stable")]
            mid = sub.size // 2
            left[node] = build(sub[:mid])
            right[node] = build(sub[mid:])
            return node

        build(np.arange(m, dtype=np.int64))
        self.node_lo = np.asarray(node_lo, dtype=float)
        self.node_hi = np.asarray(node_hi, dtype=float)
        self.left = np.asarray(left, dtype=np.int64)
        self.right = np.asarray(right, dtype=np.int64)
        self.leaf_count = np.asarray(leaf_count, dtype=np.int64)
        n_nodes = len(node_lo)
        self.leaf_tri = np.zeros((n_nodes, self.LEAF_SIZE), dtype=np.int64)
        for i, tris in enumerate(leaf_tri):
            if tris:
                self.leaf_tri[i, : len(tris)] = tris
        self.centroids = cent
        self.ntri = m
        self.kd = cKDTree(cent)
        self._slots = np.arange(self.LEAF_SIZE, dtype=np.int64)

    def distance_many(
        self,
        points: np.ndarray,
        *,
        stop_above: float | None = None,
        chunk_size: int | None = 2048,
    ) -> np.ndarray:
        """Exact distance from each point to the mesh (mm).

        ``stop_above`` enables early termination: if a chunk contains a point
        whose distance exceeds the bound, the return value has ``+inf`` for
        every not-yet-computed point (the computed chunk itself stays exact).
        ``chunk_size`` bounds the working set; ``None``/``<=0`` disables
        chunking.
        """
        pts = np.asarray(points, dtype=float)
        if pts.size == 0:
            return np.zeros(0, dtype=float)
        pts = np.ascontiguousarray(pts.reshape(-1, 3), dtype=float)
        n = int(pts.shape[0])
        if chunk_size is None or int(chunk_size) <= 0:
            size = n
        else:
            size = min(n, int(chunk_size))
        limit = None if stop_above is None else float(stop_above)
        if limit is None and size == n:
            return self._distance_block(pts)
        out = np.empty(n, dtype=float)
        for start in range(0, n, size):
            end = min(start + size, n)
            d = self._distance_block(pts[start:end])
            out[start:end] = d
            if limit is not None and d.size and float(d.max()) > limit:
                out[end:] = np.inf
                return out
        return out

    def _eval_leaf_group(self, points: np.ndarray, lp: np.ndarray, ln: np.ndarray, best: np.ndarray) -> None:
        counts = self.leaf_count[ln]
        valid = self._slots[None, :] < counts[:, None]
        flat_pts = np.repeat(lp, self.LEAF_SIZE)[valid.reshape(-1)]
        flat_tri = self.leaf_tri[ln][valid]
        if flat_tri.size == 0:
            return
        pts = points[flat_pts]
        cl = _closest_point_on_triangles(pts, self.a[flat_tri], self.b[flat_tri], self.c[flat_tri])
        diff = pts - cl
        d2 = np.einsum("ij,ij->i", diff, diff)
        padded = np.full((lp.size, self.LEAF_SIZE), np.inf, dtype=float)
        padded[valid] = d2
        leaf_best = padded.min(axis=1)
        # lp may contain the same point for several sibling leaves at one BFS
        # level, so accumulate with minimum.at rather than plain assignment.
        np.minimum.at(best, lp, leaf_best)

    def _distance_block(self, points: np.ndarray) -> np.ndarray:
        n = int(points.shape[0])
        if n == 0:
            return np.zeros(0, dtype=float)
        # Finite seed: distance to the triangle whose centroid is nearest.
        _, seed = self.kd.query(points, k=1)
        seed = np.asarray(seed, dtype=np.int64).reshape(-1)
        cl = _closest_point_on_triangles(points, self.a[seed], self.b[seed], self.c[seed])
        diff = points - cl
        best = np.einsum("ij,ij->i", diff, diff)

        active_pts = np.arange(n, dtype=np.int64)
        active_node = np.zeros(n, dtype=np.int64)
        while active_pts.size > 0:
            # A point already on the mesh (distance 0) can no longer improve.
            done = best[active_pts] <= 1e-18
            if np.any(done):
                active_pts = active_pts[~done]
                active_node = active_node[~done]
                if active_pts.size == 0:
                    break
            p = points[active_pts]
            nd = active_node
            lb = _aabb_distance(p, self.node_lo[nd], self.node_hi[nd])
            keep = (lb * lb) <= best[active_pts] + 1e-12 * np.maximum(1.0, best[active_pts])
            active_pts = active_pts[keep]
            active_node = active_node[keep]
            if active_pts.size == 0:
                break
            nd = active_node
            is_leaf = self.leaf_count[nd] > 0
            if np.any(is_leaf):
                self._eval_leaf_group(points, active_pts[is_leaf], nd[is_leaf], best)
            internal = ~is_leaf
            if np.any(internal):
                ip = active_pts[internal]
                ino = active_node[internal]
                active_pts = np.concatenate([ip, ip])
                active_node = np.concatenate([self.left[ino], self.right[ino]])
            else:
                active_pts = _EMPTY_I64
                active_node = _EMPTY_I64
        return np.sqrt(np.maximum(best, 0.0))


def _mesh_query(mesh: TriMesh) -> TriangleDistanceQuery:
    """Return a cached distance query for a mesh (one BVH/KD-tree per mesh)."""
    cached = getattr(mesh, "_distance_query", None)
    if isinstance(cached, TriangleDistanceQuery) and cached.mesh is mesh:
        return cached
    query = TriangleDistanceQuery(mesh)
    try:
        mesh._distance_query = query
    except Exception:  # pragma: no cover - exotic mesh stand-ins
        pass
    return query


# ---------------------------------------------------------------------------
# Rigid alignment
# ---------------------------------------------------------------------------
def _signed_permutation_matrices(det_sign: float) -> list[np.ndarray]:
    key = 1 if det_sign >= 0.0 else -1
    mats: list[np.ndarray] = []
    for perm in permutations(range(3)):
        for signs in product((-1.0, 1.0), repeat=3):
            P = np.zeros((3, 3), dtype=float)
            for row, col in enumerate(perm):
                P[row, col] = signs[row]
            if int(round(float(np.linalg.det(P)))) == key:
                mats.append(P)
    return mats


def _axis_angle_rotation(axis: np.ndarray, angle: float) -> np.ndarray:
    """Rodrigues rotation matrix about an arbitrary axis (radians)."""
    a = np.asarray(axis, dtype=float)
    norm = float(np.linalg.norm(a))
    if norm < 1e-15:
        return np.eye(3)
    a = a / norm
    K = np.array([[0.0, -a[2], a[1]], [a[2], 0.0, -a[0]], [-a[1], a[0], 0.0]])
    return np.eye(3) + np.sin(angle) * K + (1.0 - np.cos(angle)) * (K @ K)


def _farthest_point_sample(points: np.ndarray, k: int) -> np.ndarray:
    """Greedy farthest-point subsample: spread-out points, corners included."""
    pts = np.asarray(points, dtype=float)
    n = int(pts.shape[0])
    if n <= k:
        return pts
    center = pts.mean(axis=0)
    dmin = np.sum((pts - center) ** 2, axis=1)
    first = int(np.argmax(dmin))
    chosen = [first]
    dmin = np.sum((pts - pts[first]) ** 2, axis=1)
    for _ in range(k - 1):
        nxt = int(np.argmax(dmin))
        if float(dmin[nxt]) <= 1e-18:
            break
        chosen.append(nxt)
        dmin = np.minimum(dmin, np.sum((pts - pts[nxt]) ** 2, axis=1))
    return pts[chosen]


def _moment_degeneracy(moments: np.ndarray | None, rel_eps: float = _MOMENT_REL_EPS) -> tuple[str | None, int | None]:
    """Classify principal-moment degeneracy.

    Returns ``(kind, axis)`` where ``kind`` is:
    * ``"full"`` - all three moments coincide (cube, sphere, tetrahedron...);
      the inertia frame carries no orientation information at all;
    * ``"axis"`` - exactly two moments coincide; ``axis`` is the index (in
      ascending moment order) of the unique non-degenerate axis, i.e. the
      rotationally free axis of the shape;
    * ``None`` - all moments distinct, the inertia frame is well defined.
    """
    if moments is None:
        return None, None
    m = np.sort(np.asarray(moments, dtype=float).reshape(-1))
    if m.size < 3:
        return None, None
    scale = max(float(np.max(np.abs(m))), 1e-30)
    gap01 = abs(float(m[1] - m[0])) / scale
    gap12 = abs(float(m[2] - m[1])) / scale
    if gap01 < rel_eps and gap12 < rel_eps:
        return "full", None
    if gap01 < rel_eps:
        return "axis", 2
    if gap12 < rel_eps:
        return "axis", 0
    return None, None


def _degenerate_axis(
    base_moments: np.ndarray | None,
    head_moments: np.ndarray | None,
    rel_eps: float = _MOMENT_REL_EPS,
) -> int | None:
    """Index of the non-degenerate principal axis when two moments coincide.

    Equal principal moments make the eigenvectors inside that subspace
    arbitrary (an exporter-dependent choice), so the rotation about the
    remaining axis is geometrically meaningful and has to be searched.  Returns
    ``None`` for fully isotropic shapes or when both sides are non-degenerate.
    """
    for moments in (base_moments, head_moments):
        kind, axis = _moment_degeneracy(moments, rel_eps)
        if kind == "axis":
            return axis
    return None


def _rotation_axes_dirs() -> list[np.ndarray]:
    """Search directions for sample-pose refinement: coordinates + diagonals."""
    dirs = [np.array([1.0, 0.0, 0.0]), np.array([0.0, 1.0, 0.0]), np.array([0.0, 0.0, 1.0])]
    for combo in ((1.0, 1.0, 1.0), (1.0, 1.0, -1.0), (1.0, -1.0, 1.0), (-1.0, 1.0, 1.0)):
        v = np.asarray(combo, dtype=float)
        dirs.append(v / np.sqrt(3.0))
    return dirs


def _so3_rotations(n_axes: int = 24, n_twists: int = 8) -> np.ndarray:
    """Coarse covering of SO(3): Fibonacci-sphere axes x half-turn twist angles."""
    i = np.arange(n_axes, dtype=float)
    z = 1.0 - (2.0 * i + 1.0) / float(n_axes)
    r = np.sqrt(np.maximum(1.0 - z * z, 0.0))
    phi = i * np.pi * (3.0 - np.sqrt(5.0))
    axes = np.stack([r * np.cos(phi), r * np.sin(phi), z], axis=1)
    twists = (np.arange(n_twists, dtype=float) + 0.5) * (np.pi / float(n_twists))
    rotations = np.empty((n_axes * n_twists, 3, 3), dtype=float)
    k = 0
    for d in axes:
        for twist in twists:
            rotations[k] = _axis_angle_rotation(d, float(twist))
            k += 1
    return rotations


def _axis_rep_permutations(ub: int | None, uh: int | None, det_sign: float) -> list[np.ndarray]:
    """Representative signed permutations for axis-degenerate frames.

    Any two representations that differ only by a rotation inside the
    degenerate (equal-moment) plane are equivalent up to a shift of the angle
    swept about the unique axis, so only one representative per (axis mapping,
    sign) pair is needed: 2 for a shared unique axis, 6 when only one side is
    axis-degenerate, and all 24 in the unusual case that the unique axis sits
    at different positions on the two sides.
    """
    if ub is not None and uh is not None:
        if ub == uh:
            r0, r1 = [i for i in range(3) if i != ub]
            reps: list[np.ndarray] = []
            for sign in (1.0, -1.0):
                P = np.zeros((3, 3), dtype=float)
                P[ub, ub] = sign
                P[r0, r0] = 1.0
                P[r1, r1] = det_sign * sign
                reps.append(P)
            return reps
        return _signed_permutation_matrices(det_sign)
    if ub is None and uh is None:
        return _signed_permutation_matrices(det_sign)

    reps = []
    for anchor in range(3):
        for sign in (1.0, -1.0):
            row_of_col = [0, 0, 0]
            if uh is not None:
                # head is axis-degenerate: base column `anchor` maps to head row `uh`
                anchor_col = anchor
                row_of_col[anchor] = uh
                rem_cols = [c for c in range(3) if c != anchor]
                rem_rows = [r for r in range(3) if r != uh]
                for c, r in zip(rem_cols, rem_rows):
                    row_of_col[c] = r
            else:
                # base is axis-degenerate: base column `ub` maps to head row `anchor`
                anchor_col = ub
                row_of_col[ub] = anchor
                rem_rows = [r for r in range(3) if r != anchor]
                rem_cols = [c for c in range(3) if c != ub]
                for r, c in zip(rem_rows, rem_cols):
                    row_of_col[c] = r
            inversions = sum(1 for a in range(3) for b in range(a + 1, 3) if row_of_col[a] > row_of_col[b])
            perm_sign = -1.0 if inversions % 2 else 1.0
            other_cols = [c for c in range(3) if c != anchor_col]
            signs = [0.0, 0.0, 0.0]
            signs[anchor_col] = sign
            signs[other_cols[0]] = 1.0
            signs[other_cols[1]] = det_sign / (sign * perm_sign)
            P = np.zeros((3, 3), dtype=float)
            for c in range(3):
                P[row_of_col[c], c] = signs[c]
            reps.append(P)
    return reps


class _ChamferScorer:
    """Symmetric surface-sample Chamfer cost with cached KD-trees."""

    __slots__ = ("base", "head", "base_tree", "head_tree")

    def __init__(self, base_pts: np.ndarray, head_pts: np.ndarray):
        self.base = np.ascontiguousarray(base_pts, dtype=float)
        self.head = np.ascontiguousarray(head_pts, dtype=float)
        self.base_tree = cKDTree(self.base)
        self.head_tree = cKDTree(self.head)

    def costs(self, rotations: np.ndarray, translations: np.ndarray) -> np.ndarray:
        """Chamfer cost (mean squared, both directions) for a batch of poses."""
        rotations = np.asarray(rotations, dtype=float).reshape(-1, 3, 3)
        translations = np.asarray(translations, dtype=float).reshape(-1, 3)
        k = int(rotations.shape[0])
        if k == 0:
            return np.zeros(0, dtype=float)
        # base cloud -> head frame
        base_world = np.einsum("kij,nj->kni", rotations, self.base) + translations[:, None, :]
        d_head, _ = self.head_tree.query(base_world.reshape(-1, 3))
        # head cloud -> base frame: R^T (h - t)
        head_local = self.head[None, :, :] - translations[:, None, :]
        head_base = np.einsum("kji,knj->kni", rotations, head_local)
        d_base, _ = self.base_tree.query(head_base.reshape(-1, 3))
        d_head = d_head.reshape(k, -1)
        d_base = d_base.reshape(k, -1)
        return np.mean(d_head * d_head, axis=1) + np.mean(d_base * d_base, axis=1)

    def cost(self, rotation: np.ndarray, translation: np.ndarray) -> float:
        return float(self.costs(rotation[None, :, :], translation[None, :])[0])


def _local_sample_search(
    scorer: _ChamferScorer,
    cb: np.ndarray,
    ch: np.ndarray,
    rotation: np.ndarray,
    translation: np.ndarray,
    steps: tuple[float, ...] = (8.0, 4.0, 2.0, 1.0, 0.5, 0.25, 0.1),
) -> tuple[np.ndarray, np.ndarray, float]:
    """Coordinate search of the sample Chamfer cost on SO(3) x R^3.

    Two families of rotation perturbations are evaluated at every step:
    rotation in the base frame about the base centroid (right multiplication)
    and rotation in the head frame about the head centroid (left
    multiplication).  The two families map onto each other when base and head
    are swapped, so the reported pose is (numerically) the inverse of the pose
    obtained by aligning head to base; a one-sided base-frame search would
    break that symmetry whenever the initial pose is not the identity.  Uses
    coordinate axes plus the four body diagonals so a diagonal error direction
    does not stall coordinate descent.
    """
    R = np.array(rotation, dtype=float, copy=True)
    t = np.array(translation, dtype=float, copy=True)
    cur = scorer.cost(R, t)
    dirs = _rotation_axes_dirs()
    for step in steps:
        rad = float(np.radians(float(step)))
        Rs: list[np.ndarray] = []
        ts: list[np.ndarray] = []
        for axis in dirs:
            for sign in (1.0, -1.0):
                Rd = _axis_angle_rotation(axis, sign * rad)
                Rs.append(R @ Rd)
                ts.append(t + R @ (cb - Rd @ cb))
                Rs.append(Rd @ R)
                ts.append(Rd @ (t - ch) + ch)
        cost_arr = scorer.costs(np.stack(Rs), np.stack(ts))
        j = int(np.argmin(cost_arr))
        if float(cost_arr[j]) < cur - 1e-15:
            R, t, cur = Rs[j], ts[j], float(cost_arr[j])
    return R, t, cur


def _refine_axis_angle(
    scorer: _ChamferScorer,
    cb: np.ndarray,
    ch: np.ndarray,
    R0: np.ndarray,
    axis: np.ndarray,
    theta_deg: float,
    steps: tuple[float, ...] = (3.0, 0.5, 0.08, 0.012),
    reach: int = 5,
) -> tuple[np.ndarray, np.ndarray, float]:
    """Local angle sweep about a known free axis, coarse to fine."""
    best_theta = float(theta_deg)
    R = _axis_angle_rotation(axis, float(np.radians(best_theta))) @ R0
    t = ch - R @ cb
    cur = scorer.cost(R, t)
    for step in steps:
        thetas = best_theta + float(step) * np.arange(-reach, reach + 1, dtype=float)
        Rs = np.stack([_axis_angle_rotation(axis, float(np.radians(th))) @ R0 for th in thetas])
        ts = ch[None, :] - np.einsum("kij,j->ki", Rs, cb)
        costs = scorer.costs(Rs, ts)
        j = int(np.argmin(costs))
        if float(costs[j]) < cur - 1e-15:
            best_theta = float(thetas[j])
            R, t, cur = Rs[j], ts[j], float(costs[j])
    return R, t, cur


def _alignment_ref_points(mesh: TriMesh) -> np.ndarray:
    """Farthest vertices + random surface samples used for pose refinement."""
    pts = mesh.vertices
    if len(pts) > _REF_VERTICES:
        pts = _farthest_point_sample(pts, _REF_VERTICES)
    extra = sample_surface_points(mesh, _REF_EXTRA, np.random.default_rng(_ALIGN_SEED))
    return np.vstack([pts, extra]) if len(extra) else pts


def align_meshes_to_head(
    base_mesh: TriMesh,
    head_mesh: TriMesh,
    base_axes: np.ndarray,
    base_centroid: np.ndarray,
    head_axes: np.ndarray,
    head_centroid: np.ndarray,
    policy: Policy,
    base_moments: np.ndarray | None = None,
    head_moments: np.ndarray | None = None,
    base_query: TriangleDistanceQuery | None = None,
    head_query: TriangleDistanceQuery | None = None,
) -> tuple[np.ndarray, np.ndarray]:
    """Rigid transform R,t mapping base local coordinates onto head local ones.

    Principal-inertia frames propose the 24 proper signed axis permutations
    (principal axes of B-Rep integrals are exact and identical for identical
    shapes); candidates are scored with a symmetric surface-sample Chamfer
    distance.  No point-to-point ICP is run: on prismatic parts the
    nearest-neighbour correspondences of flat faces form a near-zero-cost
    valley that lets sampling noise rotate an exact inertia alignment by a
    fraction of a degree.  Degenerate principal moments are handled explicitly:

    * all three moments equal (cube, sphere, ...): the inertia frame is
      arbitrary, so a coarse SO(3) cover followed by local SO(3) Chamfer
      refinement is used instead of trusting the principal axes;
    * exactly two moments equal (cylinder, disc, square bar, ...): the free
      angle about the unique principal axis is swept coarse-to-fine for every
      meaningful axis permutation.

    The selected pose is then refined with a batch coordinate descent against
    exact point-to-surface distances (sampled Hausdorff / L-infinity, because
    a mean can be lowered by rotating an asymmetric edit into place).
    """
    # Independent identical streams for base and head: the same mesh gets the
    # same sample cloud regardless of whether it is passed as base or head.
    sample_n = max(96, min(400, int(policy.surface.sample_points) // 5))
    base_sc = sample_surface_points(base_mesh, sample_n, np.random.default_rng(_ALIGN_SEED))
    head_sc = sample_surface_points(head_mesh, sample_n, np.random.default_rng(_ALIGN_SEED))
    if len(base_sc) < 3 or len(head_sc) < 3:
        return np.eye(3), np.zeros(3)

    scorer = _ChamferScorer(base_sc, head_sc)
    coarse_n = max(32, min(sample_n, 100))
    coarse = _ChamferScorer(base_sc[:coarse_n], head_sc[:coarse_n])

    Vb = np.asarray(base_axes, dtype=float).reshape(3, 3)
    Vh = np.asarray(head_axes, dtype=float).reshape(3, 3)
    cb = np.asarray(base_centroid, dtype=float).reshape(3)
    ch = np.asarray(head_centroid, dtype=float).reshape(3)
    det_sign = float(np.linalg.det(Vb) * np.linalg.det(Vh))

    deg_b, ub = _moment_degeneracy(base_moments)
    deg_h, uh = _moment_degeneracy(head_moments)
    full_degenerate = deg_b == "full" or deg_h == "full"
    axis_degenerate = (not full_degenerate) and (deg_b == "axis" or deg_h == "axis")

    best_R = np.eye(3)
    best_t = np.zeros(3)
    best_cost = np.inf

    if full_degenerate:
        # Coarse covering of SO(3); pick a handful of seeds and polish them on
        # the full sample cloud before exact refinement.
        rotations = _so3_rotations(24, 8)
        translations = ch[None, :] - np.einsum("kij,j->ki", rotations, cb)
        costs = coarse.costs(rotations, translations)
        order = np.argsort(costs)[:6]
        for idx in order:
            R, t, c = _local_sample_search(scorer, cb, ch, rotations[idx], translations[idx])
            if c < best_cost:
                best_R, best_t, best_cost = R, t, c
    elif axis_degenerate:
        reps = _axis_rep_permutations(ub, uh, det_sign)
        configs: list[tuple[int, np.ndarray, np.ndarray]] = []
        for ri, P in enumerate(reps):
            R0 = Vh @ P @ Vb.T
            if uh is not None:
                axis = Vh[:, uh]
            else:
                row = int(np.argmax(np.abs(P[:, ub])))
                axis = Vh[:, row]
            configs.append((ri, R0, axis))
        thetas = np.arange(0.0, 360.0, 15.0)
        Rs: list[np.ndarray] = []
        ts: list[np.ndarray] = []
        meta: list[tuple[int, np.ndarray, np.ndarray, float]] = []
        for ri, R0, axis in configs:
            for theta in thetas:
                R = _axis_angle_rotation(axis, float(np.radians(float(theta)))) @ R0
                Rs.append(R)
                ts.append(ch - R @ cb)
                meta.append((ri, R0, axis, float(theta)))
        coarse_costs = coarse.costs(np.stack(Rs), np.stack(ts))
        order = np.argsort(coarse_costs)
        picked: list[int] = []
        seen_reps: set[int] = set()
        for idx in order:
            ri = meta[int(idx)][0]
            if ri in seen_reps:
                continue
            picked.append(int(idx))
            seen_reps.add(ri)
            if len(picked) >= 2:
                break
        if not picked:
            picked = [int(order[0])]
        for idx in picked:
            _, R0, axis, theta0 = meta[idx]
            R, t, c = _refine_axis_angle(scorer, cb, ch, R0, axis, theta0)
            if c < best_cost:
                best_R, best_t, best_cost = R, t, c
    else:
        Ps = _signed_permutation_matrices(det_sign)
        Rs_arr = np.stack([Vh @ P @ Vb.T for P in Ps])
        ts_arr = ch[None, :] - np.einsum("kij,j->ki", Rs_arr, cb)
        costs = scorer.costs(Rs_arr, ts_arr)
        idx = int(np.argmin(costs))
        best_R, best_t, best_cost = Rs_arr[idx], ts_arr[idx], float(costs[idx])

    # ---- Exact refinement against point-to-surface (sampled L-infinity) -----
    base_q = base_query if base_query is not None else _mesh_query(base_mesh)
    head_q = head_query if head_query is not None else _mesh_query(head_mesh)
    base_ref = _alignment_ref_points(base_mesh)
    head_ref = _alignment_ref_points(head_mesh)
    nb_ref = int(base_ref.shape[0])
    nh_ref = int(head_ref.shape[0])

    # Necessary condition: a pose that beats the incumbent's full maximum has
    # to beat it already on spread subsets of both reference sets, measured in
    # both directions.  The filter is exact (L-infinity is monotone under
    # taking subsets) and keeps the full-reference measurements for the
    # handful of surviving candidates.
    fb_step = max(1, nb_ref // 24)
    fh_step = max(1, nh_ref // 24)
    base_ref_filter = base_ref[::fb_step]
    head_ref_filter = head_ref[::fh_step]

    def _dir_max(Rs: np.ndarray, ts: np.ndarray, bref: np.ndarray, href: np.ndarray) -> np.ndarray:
        k = int(Rs.shape[0])
        n_b = int(bref.shape[0])
        n_h = int(href.shape[0])
        base_world = np.einsum("kij,nj->kni", Rs, bref) + ts[:, None, :]
        d1 = head_q.distance_many(
            base_world.reshape(-1, 3),
            stop_above=None,
            chunk_size=None,
        ).reshape(k, n_b).max(axis=1)
        head_rel = href[None, :, :] - ts[:, None, :]
        head_base = np.einsum("kji,knj->kni", Rs, head_rel)
        d2 = base_q.distance_many(
            head_base.reshape(-1, 3),
            stop_above=None,
            chunk_size=None,
        ).reshape(k, n_h).max(axis=1)
        return np.maximum(d1, d2)

    def exact_costs(Rs: np.ndarray, ts: np.ndarray, limit: float | None = None) -> np.ndarray:
        Rs = np.asarray(Rs, dtype=float).reshape(-1, 3, 3)
        ts = np.asarray(ts, dtype=float).reshape(-1, 3)
        k = int(Rs.shape[0])
        if k == 0:
            return np.zeros(0, dtype=float)
        if limit is not None and k > 1:
            filt = _dir_max(Rs, ts, base_ref_filter, head_ref_filter)
            eligible = filt < float(limit) - 1e-9
            costs = np.full(k, np.inf, dtype=float)
            if np.any(eligible):
                idx = np.flatnonzero(eligible)
                costs[idx] = _dir_max(Rs[idx], ts[idx], base_ref, head_ref)
            return costs
        return _dir_max(Rs, ts, base_ref, head_ref)

    current = float(exact_costs(best_R[None], best_t[None])[0])

    # A rotation error δ at radius r adds ≈ r·δ to the distances: refine until
    # the step is 0.005°, which keeps that error below 0.005 mm on a 50 mm
    # part and makes the pose (and therefore Hausdorff/Chamfer) independent of
    # which prototype is passed as base.  Rotation directions include body
    # diagonals so a diagonal error does not stall coordinate descent on the
    # non-smooth L-infinity objective.
    world_axes = np.eye(3)
    diag_axes = _rotation_axes_dirs()
    rot_step = 1.0
    tr_step = 0.5
    while (rot_step >= 0.005 or tr_step >= 0.001) and current > 1e-12:
        if rot_step >= 0.005:
            Rs = []
            ts = []
            # Body diagonals help coordinate descent escape axis-aligned
            # stalls while the step is still coarse; at fine steps the
            # coordinate directions on both frames are sufficient and keep
            # the per-round candidate count small.
            # Body diagonals only while the step is coarse enough to escape an
            # axis-aligned stall; the fine rounds use the three coordinate
            # directions in both frames, which keeps the candidate count low.
            axes = diag_axes if rot_step >= 0.1 else world_axes
            for axis in axes:
                for sign in (1.0, -1.0):
                    Rd = _axis_angle_rotation(axis, float(np.radians(sign * rot_step)))
                    # base-frame rotation about cb; its swap counterpart is the
                    # head-frame (left) rotation about ch included below.
                    Rs.append(best_R @ Rd)
                    ts.append(best_t + best_R @ (cb - Rd @ cb))
                    Rs.append(Rd @ best_R)
                    ts.append(Rd @ (best_t - ch) + ch)
            cs = exact_costs(np.stack(Rs), np.stack(ts), limit=current)
            j = int(np.argmin(cs))
            if float(cs[j]) < current - 1e-9:
                best_R, best_t, current = Rs[j], ts[j], float(cs[j])
            rot_step *= 0.5
        if tr_step >= 0.001 and current > 1e-12:
            ts = []
            # Head-frame (world) translations and base-frame translations;
            # swapping base/head exchanges the two families.
            for i in range(3):
                for sign in (1.0, -1.0):
                    ts.append(best_t + sign * tr_step * world_axes[i])
                    ts.append(best_t + sign * tr_step * (best_R @ world_axes[i]))
            cs = exact_costs(np.repeat(best_R[None], len(ts), axis=0), np.stack(ts), limit=current)
            j = int(np.argmin(cs))
            if float(cs[j]) < current - 1e-9:
                best_t, current = ts[j], float(cs[j])
            tr_step *= 0.5
    return best_R, best_t


# ---------------------------------------------------------------------------
# Surface diff result
# ---------------------------------------------------------------------------
@dataclass
class SurfaceDiff:
    computed: bool = False
    identical: bool = False
    skipped_reason: str = ""
    aligned: bool = False
    hausdorff_mm: float = 0.0
    hausdorff_base_to_head_mm: float = 0.0
    hausdorff_head_to_base_mm: float = 0.0
    chamfer_mm: float = 0.0
    mean_base_to_head_mm: float = 0.0
    mean_head_to_base_mm: float = 0.0
    p95_mm: float = 0.0
    rms_mm: float = 0.0
    tolerance_mm: float = 0.0
    exceeded: bool = False
    sample_points: int = 0
    # Not serialized to report.json; consumed by the HTML reporter:
    base_mesh: TriMesh | None = field(default=None, repr=False, compare=False)
    head_mesh: TriMesh | None = field(default=None, repr=False, compare=False)
    base_vertex_distances: np.ndarray | None = field(default=None, repr=False, compare=False)
    head_vertex_distances: np.ndarray | None = field(default=None, repr=False, compare=False)
    rotation: np.ndarray | None = field(default=None, repr=False, compare=False)
    translation: np.ndarray | None = field(default=None, repr=False, compare=False)

    def to_dict(self) -> dict:
        return {
            "computed": bool(self.computed),
            "identical": bool(self.identical),
            "skipped_reason": self.skipped_reason,
            "aligned": bool(self.aligned),
            "hausdorff_mm": round(float(self.hausdorff_mm), 6),
            "hausdorff_base_to_head_mm": round(float(self.hausdorff_base_to_head_mm), 6),
            "hausdorff_head_to_base_mm": round(float(self.hausdorff_head_to_base_mm), 6),
            "chamfer_mm": round(float(self.chamfer_mm), 6),
            "mean_base_to_head_mm": round(float(self.mean_base_to_head_mm), 6),
            "mean_head_to_base_mm": round(float(self.mean_head_to_base_mm), 6),
            "p95_mm": round(float(self.p95_mm), 6),
            "rms_mm": round(float(self.rms_mm), 6),
            "tolerance_mm": round(float(self.tolerance_mm), 6),
            "exceeded": bool(self.exceeded),
            "sample_points": int(self.sample_points),
        }

    def aligned_base_mesh(self) -> TriMesh | None:
        if self.base_mesh is None:
            return None
        if self.rotation is None or self.translation is None:
            return self.base_mesh
        return self.base_mesh.transformed(self.rotation, self.translation)


def _prototype_order_key(proto: Prototype) -> tuple:
    """Stable, swap-antisymmetric key used to canonicalise the pair order.

    Alignment has local minima and its refinement samples a finite subset of
    each surface, so ``align(base, head)`` and ``align(head, base)`` may stop
    at two equivalent poses with tiny numerical differences.  Running the
    search only for the canonical ordering (and inverting its rigid transform
    for the other direction) makes Hausdorff/Chamfer exactly symmetric under
    a base/head swap while leaving the result deterministic.
    """
    m = proto.metrics

    def r(value) -> float:
        return round(float(value), 9)

    def vec(value) -> tuple:
        if value is None:
            return ()
        arr = np.asarray(value, dtype=float).ravel()
        return tuple(round(float(v), 9) for v in arr)

    return (
        vec(getattr(m, "principal_moments", None)),
        vec(getattr(m, "centroid", None)),
        r(getattr(m, "char_size", 0.0)),
        vec(getattr(m, "principal_axes", None)),
        r(getattr(m, "volume", 0.0)),
        r(getattr(m, "surface_area", 0.0)),
    )


def compare_surfaces(base_proto: Prototype, head_proto: Prototype, policy: Policy) -> SurfaceDiff:
    """Tessellate, align and measure L3 distances for a pair of prototypes."""
    base_mesh = mesh_for_prototype(base_proto, policy.surface)
    head_mesh = mesh_for_prototype(head_proto, policy.surface)
    base_query = _mesh_query(base_mesh)
    head_query = _mesh_query(head_mesh)

    # Canonical pair orientation: the alignment search only ever runs from the
    # canonical "first" prototype to the canonical "second" one.  A swap then
    # reuses exactly the same measured point sets and rigid transform, only
    # inverted, which makes both directional maxima and Chamfer bit-for-bit
    # symmetric (up to the rigid inversion itself).
    if _prototype_order_key(base_proto) <= _prototype_order_key(head_proto):
        R, t = align_meshes_to_head(
            base_mesh,
            head_mesh,
            base_proto.metrics.principal_axes,
            base_proto.metrics.centroid,
            head_proto.metrics.principal_axes,
            head_proto.metrics.centroid,
            policy,
            base_moments=base_proto.metrics.principal_moments,
            head_moments=head_proto.metrics.principal_moments,
            base_query=base_query,
            head_query=head_query,
        )
    else:
        R_rev, t_rev = align_meshes_to_head(
            head_mesh,
            base_mesh,
            head_proto.metrics.principal_axes,
            head_proto.metrics.centroid,
            base_proto.metrics.principal_axes,
            base_proto.metrics.centroid,
            policy,
            base_moments=head_proto.metrics.principal_moments,
            head_moments=base_proto.metrics.principal_moments,
            base_query=head_query,
            head_query=base_query,
        )
        R = R_rev.T
        t = -(R_rev.T @ t_rev)
    base_aligned = base_mesh.transformed(R, t)

    # Area-weighted query points: one independent stream per side so base/head
    # swap exchanges the two directional distance sets exactly.
    n_samples = int(policy.surface.sample_points)
    base_rand = sample_surface_points(base_mesh, n_samples, np.random.default_rng(_DIST_SEED))
    head_rand = sample_surface_points(head_mesh, n_samples, np.random.default_rng(_DIST_SEED))
    if len(base_rand):
        base_rand = base_rand @ R.T + t
    base_points = np.vstack([base_aligned.vertices, base_rand]) if len(base_rand) else base_aligned.vertices
    head_points = np.vstack([head_mesh.vertices, head_rand]) if len(head_rand) else head_mesh.vertices

    d_bh = head_query.distance_many(base_points)  # base -> head
    # Distances head -> base are measured in the base mesh's own frame through
    # the cached base query (R^T (h - t)); this avoids rebuilding a BVH for the
    # aligned copy and is exactly the inverse rigid transform.
    head_points_base = (head_points - t) @ R
    d_hb = base_query.distance_many(head_points_base)  # head -> base

    max_bh = float(d_bh.max()) if d_bh.size else 0.0
    max_hb = float(d_hb.max()) if d_hb.size else 0.0
    mean_bh = float(d_bh.mean()) if d_bh.size else 0.0
    mean_hb = float(d_hb.mean()) if d_hb.size else 0.0
    both = np.concatenate([d_bh, d_hb])
    hausdorff = max(max_bh, max_hb)
    tolerance = policy.surface.allowed(
        max(float(base_proto.metrics.char_size), float(head_proto.metrics.char_size))
    )
    exceeded = hausdorff > tolerance + 1e-9

    nb_v = base_mesh.vertex_count
    nh_v = head_mesh.vertex_count
    return SurfaceDiff(
        computed=True,
        identical=False,
        skipped_reason="",
        aligned=True,
        hausdorff_mm=hausdorff,
        hausdorff_base_to_head_mm=max_bh,
        hausdorff_head_to_base_mm=max_hb,
        chamfer_mm=0.5 * (mean_bh + mean_hb),
        mean_base_to_head_mm=mean_bh,
        mean_head_to_base_mm=mean_hb,
        p95_mm=float(np.percentile(both, 95)) if both.size else 0.0,
        rms_mm=float(np.sqrt(np.mean(both * both))) if both.size else 0.0,
        tolerance_mm=tolerance,
        exceeded=exceeded,
        sample_points=int(len(base_points) + len(head_points)),
        base_mesh=base_mesh,
        head_mesh=head_mesh,
        base_vertex_distances=d_bh[:nb_v].copy(),
        head_vertex_distances=d_hb[:nh_v].copy(),
        rotation=R,
        translation=t,
    )
