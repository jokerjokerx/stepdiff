"""Unit tests for pure-numpy geometry primitives: OBB IoU, BVH distances, rigid helpers."""

from __future__ import annotations

import math

import numpy as np
import pytest

from stepdiff.diff.geometry import OrientedBox, obb_iou
from stepdiff.diff.meshing import TriMesh
from stepdiff.diff.surface import (
    TriangleDistanceQuery,
    _axis_angle_rotation,
    _closest_point_on_triangles,
    _farthest_point_sample,
    _signed_permutation_matrices,
)
from stepdiff.models import IngestError


def _box(center=(0.0, 0.0, 0.0), half=(1.0, 1.0, 1.0), axes=None) -> OrientedBox:
    return OrientedBox(
        center=np.asarray(center, dtype=float),
        axes=np.eye(3) if axes is None else np.asarray(axes, dtype=float),
        half=np.asarray(half, dtype=float),
    )


def _rot_z(deg: float) -> np.ndarray:
    a = math.radians(deg)
    c, s = math.cos(a), math.sin(a)
    return np.array([[c, -s, 0.0], [s, c, 0.0], [0.0, 0.0, 1.0]])


# ---------------------------------------------------------------------------
# OBB intersection / IoU
# ---------------------------------------------------------------------------
def test_obb_corners_volume_and_aabb():
    box = _box(center=(1.0, 2.0, 3.0), half=(1.0, 2.0, 0.5))
    assert box.volume == pytest.approx(8.0)
    assert box.corners().shape == (8, 3)
    lo, hi = box.aabb()
    assert np.allclose(lo, [0.0, 0.0, 2.5])
    assert np.allclose(hi, [2.0, 4.0, 3.5])
    inside = box.contains(np.array([[1.0, 2.0, 3.0], [1.0, 2.0, 3.6]]))
    assert list(inside) == [True, False]


def test_obb_iou_identity_half_shift_disjoint():
    a = _box()
    assert obb_iou(a, a) == pytest.approx(1.0, abs=1e-9)

    shifted = _box(center=(1.0, 0.0, 0.0))
    # Intersection 1*2*2 = 4, union 8+8-4 = 12 -> 1/3.
    assert obb_iou(a, shifted) == pytest.approx(1.0 / 3.0, abs=1e-6)

    assert obb_iou(a, _box(center=(10.0, 0.0, 0.0))) == pytest.approx(0.0, abs=1e-9)


def test_obb_iou_nested_boxes():
    outer = _box(half=(1.0, 1.0, 1.0))
    inner = _box(half=(0.5, 0.5, 0.5))
    # inner volume 1, outer volume 8, union 8 -> 1/8.
    assert obb_iou(outer, inner) == pytest.approx(1.0 / 8.0, abs=1e-6)

    slab = _box(half=(1.0, 1.0, 0.5))
    # slab volume 4 inside outer -> 4/8.
    assert obb_iou(outer, slab) == pytest.approx(0.5, abs=1e-6)


def test_obb_iou_rotated_square_is_invariant_to_argument_order():
    a = _box()
    b = _box(axes=_rot_z(45.0))
    # Intersection of two unit-half squares at 45 deg: octagon area 8 - 4*(2-sqrt2)^2/2.
    # Overlap of the two squares is a regular octagon: 4*(2*sqrt(2) - 2).
    intersection_area = 4.0 * (2.0 * math.sqrt(2.0) - 2.0)
    intersection_volume = 2.0 * intersection_area
    expected = intersection_volume / (8.0 + 8.0 - intersection_volume)
    assert expected == pytest.approx(1.0 / math.sqrt(2.0), abs=1e-9)
    assert obb_iou(a, b) == pytest.approx(expected, abs=1e-6)
    assert obb_iou(b, a) == pytest.approx(expected, abs=1e-6)


def test_obb_iou_touching_face_is_zero_volume():
    a = _box()
    b = _box(center=(2.0, 0.0, 0.0))  # faces touch at x=1 only
    assert obb_iou(a, b) == pytest.approx(0.0, abs=1e-9)


# ---------------------------------------------------------------------------
# Point-to-triangle distance helpers
# ---------------------------------------------------------------------------
def test_closest_point_on_triangles_regions():
    a = np.array([[0.0, 0.0, 0.0]])
    b = np.array([[1.0, 0.0, 0.0]])
    c = np.array([[0.0, 1.0, 0.0]])
    # Interior projection.
    p = np.array([[0.2, 0.2, 3.0]])
    cl = _closest_point_on_triangles(p, a, b, c)
    assert np.allclose(cl, [[0.2, 0.2, 0.0]])
    # Beyond the hypotenuse: nearest point is on edge BC.
    p = np.array([[1.0, 1.0, 0.0]])
    cl = _closest_point_on_triangles(p, a, b, c)
    assert np.allclose(cl, [[0.5, 0.5, 0.0]])
    # Vertex regions.
    for p, expected in (
        ([[-1.0, -1.0, 0.0]], [0.0, 0.0, 0.0]),
        ([[2.0, -1.0, 0.0]], [1.0, 0.0, 0.0]),
        ([[-1.0, 2.0, 0.0]], [0.0, 1.0, 0.0]),
    ):
        assert np.allclose(_closest_point_on_triangles(np.array(p), a, b, c), [expected])


def test_closest_point_degenerate_triangle_is_finite():
    pts = np.zeros((1, 3))
    cl = _closest_point_on_triangles(np.array([[1.0, 2.0, 2.0]]), pts, pts, pts)
    assert np.all(np.isfinite(cl))
    assert np.allclose(cl, [[0.0, 0.0, 0.0]])


# ---------------------------------------------------------------------------
# TriangleDistanceQuery (BVH)
# ---------------------------------------------------------------------------
def _single_triangle_mesh() -> TriMesh:
    return TriMesh(
        vertices=np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]]),
        triangles=np.array([[0, 1, 2]], dtype=np.int32),
    )


def test_triangle_query_known_distances():
    q = TriangleDistanceQuery(_single_triangle_mesh())
    pts = np.array(
        [
            [0.2, 0.2, 0.0],  # on the triangle
            [0.2, 0.2, 3.0],  # above the interior
            [-1.0, 0.0, 0.0],  # nearest vertex A
            [0.0, 2.0, 0.0],  # nearest vertex C (projection on BC falls outside)
            [3.0, 3.0, 0.0],  # nearest interior of edge BC: 5/sqrt2
            [2.0, -1.0, 0.0],  # nearest vertex B: sqrt(1^2 + 1^2)
            [1.0, 0.0, 4.0],  # above vertex B
        ]
    )
    d = q.distance_many(pts)
    expected = [0.0, 3.0, 1.0, 1.0, 5.0 / math.sqrt(2.0), math.sqrt(2.0), 4.0]
    assert np.allclose(d, expected, atol=1e-9)


def test_triangle_query_matches_brute_force_on_random_cloud():
    rng = np.random.default_rng(7)
    verts = np.array(
        [[0.0, 0.0, 0.0], [4.0, 0.0, 0.0], [4.0, 3.0, 0.0], [0.0, 3.0, 0.0], [1.0, 1.0, 2.5]]
    )
    tris = np.array([[0, 1, 2], [0, 2, 3], [0, 1, 4], [1, 2, 4], [2, 3, 4], [3, 0, 4]], dtype=np.int32)
    mesh = TriMesh(vertices=verts, triangles=tris)
    q = TriangleDistanceQuery(mesh)
    pts = rng.uniform(-2.0, 6.0, size=(80, 3))
    got = q.distance_many(pts)

    a, b, c = mesh.triangle_vertices()
    for i, p in enumerate(pts):
        pp = np.broadcast_to(p, a.shape)
        cl = _closest_point_on_triangles(pp, a, b, c)
        ref = float(np.min(np.linalg.norm(pp - cl, axis=1)))
        assert got[i] == pytest.approx(ref, abs=1e-9)


def test_triangle_query_empty_input_and_invalid_mesh():
    q = TriangleDistanceQuery(_single_triangle_mesh())
    assert q.distance_many(np.zeros((0, 3))).shape == (0,)

    empty = TriMesh(vertices=np.zeros((3, 3)), triangles=np.zeros((0, 3), dtype=np.int32))
    with pytest.raises(IngestError):
        TriangleDistanceQuery(empty)


# ---------------------------------------------------------------------------
# Rigid transform helpers
# ---------------------------------------------------------------------------
def test_axis_angle_rotation_rodrigues():
    axis = np.array([0.0, 0.0, 1.0])
    r = _axis_angle_rotation(axis, math.pi / 2.0)
    assert np.allclose(r @ np.array([1.0, 0.0, 0.0]), [0.0, 1.0, 0.0], atol=1e-12)
    assert np.allclose(r @ np.array([0.0, 1.0, 0.0]), [-1.0, 0.0, 0.0], atol=1e-12)
    assert np.allclose(r @ r.T, np.eye(3), atol=1e-12)
    assert np.linalg.det(r) == pytest.approx(1.0)

    assert np.allclose(_axis_angle_rotation(axis, 0.0), np.eye(3))

    tilt = np.array([1.0, 2.0, 3.0]) / math.sqrt(14.0)
    r2 = _axis_angle_rotation(tilt, 0.7)
    assert np.allclose(r2 @ tilt, tilt, atol=1e-12)
    assert np.allclose(r2 @ r2.T, np.eye(3), atol=1e-12)


def test_signed_permutation_matrices_partition_the_octahedral_group():
    pos = _signed_permutation_matrices(1.0)
    neg = _signed_permutation_matrices(-1.0)
    assert len(pos) == 24 and len(neg) == 24
    seen = set()
    for m in pos + neg:
        assert np.allclose(m @ m.T, np.eye(3))
        key = tuple(np.round(m.astype(int).reshape(-1)).tolist())
        assert key not in seen
        seen.add(key)
    assert all(np.linalg.det(m) == pytest.approx(1.0) for m in pos)
    assert all(np.linalg.det(m) == pytest.approx(-1.0) for m in neg)


def test_farthest_point_sample_spreads_points_and_handles_k_gt_n():
    line = np.stack([np.linspace(0.0, 10.0, 11), np.zeros(11), np.zeros(11)], axis=1)[:, :3]
    picked = _farthest_point_sample(line, 3)
    assert picked.shape == (3, 3)
    # First pick is the point farthest from the mean, then the two extremes dominate.
    xs = sorted(float(p[0]) for p in picked)
    assert xs[0] == pytest.approx(0.0) and xs[-1] == pytest.approx(10.0)
    assert all(any(np.allclose(p, q) for q in line) for p in picked)

    allpts = _farthest_point_sample(line, 50)
    assert allpts.shape == (11, 3)

    dup = np.zeros((5, 3))
    assert _farthest_point_sample(dup, 3).shape[0] >= 1
