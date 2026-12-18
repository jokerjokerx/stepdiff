"""Spatial helpers: oriented bounding boxes in world space and exact box-box IoU.

Used by BOM alignment (L3 OBB IoU fallback) and world-space reporting.  All
boxes are rigidly transformed by the instance placement; no approximation
(no AABB proxy, no voxel grid) is involved in the IoU computed here: the
intersection polytope of two parallelepipeds is built from their corner/edge
clipping points and its exact volume is measured with a convex hull.
"""

from __future__ import annotations

from dataclasses import dataclass
from itertools import product

import numpy as np
from scipy.spatial import ConvexHull, QhullError

from ..models import PartInstance, Prototype


@dataclass(frozen=True)
class OrientedBox:
    """Oriented box with orthonormal columns in ``axes``."""

    center: np.ndarray  # (3,)
    axes: np.ndarray  # (3, 3), columns = local box axes in world frame
    half: np.ndarray  # (3,) half extents along ``axes``

    @property
    def volume(self) -> float:
        return float(8.0 * np.prod(self.half))

    @property
    def circumradius(self) -> float:
        return float(np.linalg.norm(self.half))

    def corners(self) -> np.ndarray:
        signs = np.array(list(product((-1.0, 1.0), repeat=3)), dtype=float)  # 8x3
        local = signs * self.half[None, :]
        return self.center[None, :] + local @ self.axes.T

    def aabb(self) -> tuple[np.ndarray, np.ndarray]:
        corners = self.corners()
        return corners.min(axis=0), corners.max(axis=0)

    def contains(self, points: np.ndarray, tol: float = 1e-8) -> np.ndarray:
        local = (np.asarray(points, dtype=float) - self.center[None, :]) @ self.axes
        return np.all(np.abs(local) <= self.half[None, :] + tol, axis=1)

    def to_dict(self) -> dict:
        return {
            "center": [float(x) for x in self.center],
            "axes": [[float(x) for x in row] for row in self.axes],
            "half_extents": [float(x) for x in self.half],
        }


def local_obb(proto: Prototype) -> OrientedBox:
    m = proto.metrics
    return OrientedBox(
        center=np.asarray(m.obb_center, dtype=float),
        axes=np.asarray(m.obb_axes, dtype=float),
        half=np.asarray(m.obb_dims, dtype=float) / 2.0,
    )


def world_obb(inst: PartInstance) -> OrientedBox:
    """Rigidly transform an instance prototype's local OBB into world space."""
    if inst.proto is None:
        raise ValueError(f"instance {inst.path!r} has no resolved prototype")
    m = inst.proto.metrics
    R = inst.world[:3, :3]
    t = inst.world[:3, 3]
    return OrientedBox(
        center=R @ np.asarray(m.obb_center, dtype=float) + t,
        axes=R @ np.asarray(m.obb_axes, dtype=float),
        half=np.asarray(m.obb_dims, dtype=float) / 2.0,
    )


def _box_edges(box: OrientedBox) -> list[tuple[np.ndarray, np.ndarray]]:
    corners = box.corners()  # index bits: bit0=x, bit1=y, bit2=z
    edges: list[tuple[np.ndarray, np.ndarray]] = []
    for i in range(8):
        for bit in (1, 2, 4):
            j = i | bit
            if j != i:
                edges.append((corners[i], corners[j]))
    return edges


def _points_in_box(box: OrientedBox, points: np.ndarray, tol: float = 1e-7) -> np.ndarray:
    if points.size == 0:
        return np.zeros(0, dtype=bool)
    return box.contains(points, tol=tol)


def _edge_plane_intersections(
    box_a: OrientedBox, box_b: OrientedBox
) -> list[np.ndarray]:
    """Points where edges of ``box_a`` cross the boundary planes of ``box_b``."""
    pts: list[np.ndarray] = []
    if box_b.half.min() <= 0.0 or box_a.half.min() <= 0.0:
        return pts
    for p0, p1 in _box_edges(box_a):
        d = p1 - p0
        for k in range(3):
            axis = box_b.axes[:, k]
            f0 = float((p0 - box_b.center) @ axis)
            f1 = float((p1 - box_b.center) @ axis)
            df = f1 - f0
            if abs(df) < 1e-14:
                continue
            for plane in (box_b.half[k], -box_b.half[k]):
                t = (plane - f0) / df
                if -1e-9 <= t <= 1.0 + 1e-9:
                    tc = min(1.0, max(0.0, t))
                    q = p0 + tc * d
                    # Inside all other planes of B?
                    if np.all(np.abs((q - box_b.center) @ box_b.axes) <= box_b.half + 1e-7):
                        pts.append(q)
    return pts


def obb_intersection_volume(a: OrientedBox, b: OrientedBox) -> float:
    """Exact volume of the intersection of two oriented boxes (mm^3)."""
    if a.half.min() <= 0.0 or b.half.min() <= 0.0:
        return 0.0
    # Cheap rejection: disjoint world AABBs or circum-spheres.
    alo, ahi = a.aabb()
    blo, bhi = b.aabb()
    if np.any(alo > bhi + 1e-9) or np.any(blo > ahi + 1e-9):
        return 0.0
    if np.linalg.norm(a.center - b.center) > a.circumradius + b.circumradius + 1e-9:
        return 0.0

    corners_a = a.corners()
    corners_b = b.corners()
    collected: list[np.ndarray] = []

    inside_a = _points_in_box(a, corners_b)
    if np.any(inside_a):
        collected.extend(corners_b[inside_a])
    inside_b = _points_in_box(b, corners_a)
    if np.any(inside_b):
        collected.extend(corners_a[inside_b])
    collected.extend(_edge_plane_intersections(a, b))
    collected.extend(_edge_plane_intersections(b, a))

    if len(collected) < 4:
        return 0.0
    pts = np.vstack(collected)
    # De-duplicate near-identical points (edge hits are produced repeatedly by
    # several plane constraints meeting at the same corner).
    pts = np.unique(np.round(pts, 8), axis=0)
    if len(pts) < 4:
        return 0.0
    try:
        hull = ConvexHull(pts)
        volume = float(hull.volume)
    except (QhullError, ValueError):
        return 0.0
    if not np.isfinite(volume) or volume <= 1e-12:
        return 0.0
    return volume


def obb_iou(a: OrientedBox, b: OrientedBox) -> float:
    """Intersection-over-union of two oriented boxes in world space."""
    va, vb = a.volume, b.volume
    if va <= 1e-12 or vb <= 1e-12:
        return 0.0
    inter = obb_intersection_volume(a, b)
    if inter <= 0.0:
        return 0.0
    union = va + vb - inter
    if union <= 1e-12:
        return 0.0
    return float(min(1.0, inter / union))
