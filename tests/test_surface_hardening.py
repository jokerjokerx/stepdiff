"""Hardening tests for L3 surface distance (surface.py / meshing.py).

Covers the failure modes that sampling-based Hausdorff implementations hit in
practice:

* exact point-to-triangle queries with chunking / early termination and
  degenerate or empty meshes;
* rigid alignment of shapes whose principal moments are degenerate (cube,
  sphere, cylinder) and of asymmetric parts under a rotation + translation;
* base/head swap symmetry of the reported Hausdorff and Chamfer distances;
* re-tessellation at a different deflection for the same geometry (no false
  positive, stale cache invalidated);
* tiny (single triangle) meshes.

The geometric fixtures are shared per module so the whole file stays fast.
"""

from __future__ import annotations

import math
from types import SimpleNamespace

import numpy as np
import pytest
from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder, BRepPrimAPI_MakeSphere
from OCP.gp import gp_Ax1, gp_Dir, gp_Pnt, gp_Trsf, gp_Vec

from stepdiff.diff.meshing import (
    TriMesh,
    mesh_for_prototype,
    sample_surface_points,
)
from stepdiff.diff.surface import (
    TriangleDistanceQuery,
    _axis_angle_rotation,
    _moment_degeneracy,
    _mesh_query,
    compare_surfaces,
    _so3_rotations,
)
from stepdiff.ingest.metrics import compute_shape_metrics
from stepdiff.models import IngestError, Prototype
from stepdiff.policy import Policy
from stepgen import make_plate_with_hole


# ---------------------------------------------------------------------------
# shape / prototype helpers
# ---------------------------------------------------------------------------
def _rotate(shape, axis: tuple[float, float, float], degrees: float):
    trsf = gp_Trsf()
    trsf.SetRotation(gp_Ax1(gp_Pnt(0.0, 0.0, 0.0), gp_Dir(*axis)), math.radians(degrees))
    return BRepBuilderAPI_Transform(shape, trsf, True).Shape()


def _translate(shape, shift: tuple[float, float, float]):
    trsf = gp_Trsf()
    trsf.SetTranslation(gp_Vec(*shift))
    return BRepBuilderAPI_Transform(shape, trsf, True).Shape()


def _proto(name: str, shape) -> Prototype:
    metrics = compute_shape_metrics(shape)
    return Prototype(key=(1,), name=name, metrics=metrics, shape=shape)


def _policy(deflection: float = 0.02, sample_points: int = 600) -> Policy:
    policy = Policy.load(None)
    policy.surface.deflection = deflection
    policy.surface.sample_points = sample_points
    return policy


@pytest.fixture(scope="module")
def default_policy() -> Policy:
    return _policy()


@pytest.fixture(scope="module")
def cube_pair():
    box = BRepPrimAPI_MakeBox(20.0, 20.0, 20.0).Shape()
    head = _translate(_rotate(box, (1.0, 2.0, 3.0), 37.0), (5.0, -3.0, 2.0))
    return _proto("cube", box), _proto("cube_rot", head)


@pytest.fixture(scope="module")
def cylinder_pair():
    cyl = BRepPrimAPI_MakeCylinder(8.0, 24.0).Shape()
    head = _translate(_rotate(cyl, (1.0, 2.0, 3.0), 43.0), (-4.0, 7.0, -1.0))
    return _proto("cyl", cyl), _proto("cyl_rot", head)


@pytest.fixture(scope="module")
def sphere_pair():
    base = BRepPrimAPI_MakeSphere(10.0).Shape()
    head = _translate(_rotate(BRepPrimAPI_MakeSphere(11.0).Shape(), (1.0, 2.0, 3.0), 41.0), (3.0, -2.0, 4.0))
    return _proto("sphere10", base), _proto("sphere11", head)


@pytest.fixture(scope="module")
def bracket_pair():
    base = make_plate_with_hole()
    head = _translate(_rotate(make_plate_with_hole(hole_x=28.0), (0.0, 0.0, 1.0), 25.0), (3.0, -4.0, 0.0))
    return _proto("bracket", base), _proto("bracket_head", head)


# ---------------------------------------------------------------------------
# query hardening
# ---------------------------------------------------------------------------
def _square_mesh() -> TriMesh:
    vertices = np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [1.0, 1.0, 0.0], [0.0, 1.0, 0.0]])
    triangles = np.array([[0, 1, 2], [0, 2, 3]], dtype=np.int64)
    return TriMesh(vertices=vertices, triangles=triangles, deflection=0.02, angular_deflection=0.25)


def test_triangle_query_chunking_is_exact_and_early_stop_is_sound():
    mesh = _square_mesh()
    query = TriangleDistanceQuery(mesh)
    # First points are 0.5 mm above the plane, the rest are increasingly far.
    near = np.array([[0.2, 0.2, 0.5], [0.8, 0.2, 0.5], [0.8, 0.8, 0.5], [0.2, 0.8, 0.5]])
    far = np.array([[10.0, 10.0, 5.0], [-5.0, -5.0, 8.0], [0.5, 0.5, 12.0]])
    points = np.vstack([near, far])

    exact = query.distance_many(points)
    assert exact.shape == (points.shape[0],)
    assert np.allclose(exact[:4], 0.5)
    # Brute-force reference: z distance to the square, offset outside its bounds.
    for i, p in enumerate(points):
        cx = min(max(p[0], 0.0), 1.0)
        cy = min(max(p[1], 0.0), 1.0)
        assert exact[i] == pytest.approx(math.sqrt((p[0] - cx) ** 2 + (p[1] - cy) ** 2 + p[2] ** 2), abs=1e-12)

    chunked = query.distance_many(points, chunk_size=3)
    assert np.allclose(chunked, exact, atol=1e-12)
    assert np.allclose(query.distance_many(points, chunk_size=1), exact, atol=1e-12)

    # chunk_size=3: chunk 0 = near points, chunk 1 contains the first far
    # point -> its maximum exceeds 1.0, so everything after chunk 1 is +inf.
    early = query.distance_many(points, stop_above=1.0, chunk_size=3)
    assert np.allclose(early[:6], exact[:6])
    assert np.all(np.isposinf(early[6:]))
    # A threshold above every distance must not discard anything.
    loose = query.distance_many(points, stop_above=100.0, chunk_size=3)
    assert np.allclose(loose, exact, atol=1e-12)
    # Empty input never fails.
    assert query.distance_many(np.zeros((0, 3))).shape == (0,)


def test_triangle_query_degenerate_triangle_and_empty_mesh():
    point_tri = TriMesh(
        vertices=np.zeros((3, 3)),
        triangles=np.array([[0, 1, 2]], dtype=np.int64),
        deflection=0.02,
        angular_deflection=0.25,
    )
    query = TriangleDistanceQuery(point_tri)
    dist = query.distance_many(np.array([[3.0, 4.0, 0.0], [1.0, 2.0, 2.0]]))
    assert np.all(np.isfinite(dist))
    assert dist == pytest.approx([5.0, 3.0], abs=1e-12)

    empty = TriMesh(vertices=np.zeros((0, 3)), triangles=np.zeros((0, 3), dtype=np.int64))
    with pytest.raises(IngestError):
        TriangleDistanceQuery(empty)
    assert sample_surface_points(empty, 10, np.random.default_rng(0)).shape == (0, 3)
    assert sample_surface_points(_square_mesh(), 0, np.random.default_rng(0)).shape == (0, 3)
    assert sample_surface_points(point_tri, 5, np.random.default_rng(0)).shape == (0, 3)  # zero total area


def test_query_cache_transform_and_sampling_determinism():
    mesh = _square_mesh()
    query = _mesh_query(mesh)
    assert _mesh_query(mesh) is query
    aligned = mesh.transformed(_axis_angle_rotation(np.array([0.0, 0.0, 1.0]), 0.7), np.array([1.0, -2.0, 3.0]))
    assert _mesh_query(aligned) is not query  # transformed copies own their BVH
    assert np.allclose(aligned.triangle_areas(), mesh.triangle_areas())
    assert np.allclose(aligned.triangle_areas().sum(), 1.0)
    pts = np.array([[0.3, 0.4, 1.5], [1.5, 1.5, 2.0], [0.7, 0.2, 0.1]])
    base_d = query.distance_many((pts - np.array([1.0, -2.0, 3.0])) @ _axis_angle_rotation(np.array([0.0, 0.0, 1.0]), 0.7))
    aligned_d = _mesh_query(aligned).distance_many(pts)
    assert np.allclose(base_d, aligned_d, atol=1e-12)

    s1 = sample_surface_points(mesh, 128, np.random.default_rng(7))
    s2 = sample_surface_points(mesh, 128, np.random.default_rng(7))
    assert np.array_equal(s1, s2)
    assert s1.shape == (128, 3)
    assert np.all(s1[:, 0] >= -1e-12) and np.all(s1[:, 0] <= 1.0 + 1e-12)
    assert np.all(s1[:, 1] >= -1e-12) and np.all(s1[:, 1] <= 1.0 + 1e-12)
    assert np.allclose(s1[:, 2], 0.0, atol=1e-12)


# ---------------------------------------------------------------------------
# principal-moment degeneracy classification
# ---------------------------------------------------------------------------
def test_moment_degeneracy_classification():
    assert _moment_degeneracy(np.array([5.0, 5.0, 5.0])) == ("full", None)
    assert _moment_degeneracy(np.array([2.0, 8.0, 8.0])) == ("axis", 0)
    assert _moment_degeneracy(np.array([2.0, 2.0, 8.0])) == ("axis", 2)
    assert _moment_degeneracy(np.array([2.0, 5.0, 8.0])) == (None, None)
    assert _moment_degeneracy(None) == (None, None)
    assert _moment_degeneracy(np.array([2.0, 2.0, 8.0]) * (1.0 + 1e-9)) == ("axis", 2)


def test_so3_cover_contains_proper_rotations():
    rotations = _so3_rotations(12, 4)
    assert rotations.shape == (48, 3, 3)
    assert np.allclose(np.einsum("kij,klj->kil", rotations, rotations), np.eye(3)[None, :, :], atol=1e-12)
    assert np.allclose(np.linalg.det(rotations), 1.0, atol=1e-12)


# ---------------------------------------------------------------------------
# degenerate / symmetric alignment
# ---------------------------------------------------------------------------
def test_cube_equal_moments_aligns_under_rotation_and_translation(cube_pair, default_policy):
    base, head = cube_pair
    assert np.allclose(base.metrics.principal_moments, base.metrics.principal_moments[0], rtol=1e-9)

    diff_ab = compare_surfaces(base, head, default_policy)
    diff_ba = compare_surfaces(head, base, default_policy)

    # Same cube, arbitrary orientation: the false-positive Hausdorff must stay
    # tiny (well below the 0.08 mm tolerance), not the 8 mm of a misalignment.
    assert diff_ab.aligned and diff_ab.computed
    assert diff_ab.hausdorff_mm < 0.01
    assert diff_ba.hausdorff_mm < 0.01
    assert diff_ab.exceeded is False and diff_ba.exceeded is False
    assert abs(diff_ab.hausdorff_mm - diff_ba.hausdorff_mm) < 2e-3
    assert abs(diff_ab.chamfer_mm - diff_ba.chamfer_mm) < 2e-3
    for diff in (diff_ab, diff_ba):
        assert np.linalg.det(diff.rotation) == pytest.approx(1.0, abs=1e-9)
        assert np.allclose(diff.rotation.T @ diff.rotation, np.eye(3), atol=1e-9)


def test_cylinder_axis_degenerate_aligns_under_tilt(cylinder_pair, default_policy):
    base, head = cylinder_pair
    assert _moment_degeneracy(base.metrics.principal_moments) == ("axis", 0)

    diff_ab = compare_surfaces(base, head, default_policy)
    diff_ba = compare_surfaces(head, base, default_policy)
    assert diff_ab.hausdorff_mm < 0.01
    assert diff_ba.hausdorff_mm < 0.01
    assert abs(diff_ab.hausdorff_mm - diff_ba.hausdorff_mm) < 5e-3
    assert diff_ab.exceeded is False and diff_ba.exceeded is False


def test_sphere_full_degenerate_aligns_by_scale(sphere_pair, default_policy):
    # Sphere: all three moments equal; a rescaled sphere must align by its
    # centre and report the radial difference (~1 mm), not a random mismatch.
    s_base, s_head = sphere_pair
    assert _moment_degeneracy(s_base.metrics.principal_moments) == ("full", None)
    sd_ab = compare_surfaces(s_base, s_head, default_policy)
    sd_ba = compare_surfaces(s_head, s_base, default_policy)
    assert sd_ab.hausdorff_mm == pytest.approx(1.0, abs=0.05)
    assert sd_ba.hausdorff_mm == pytest.approx(1.0, abs=0.05)
    assert abs(sd_ab.hausdorff_mm - sd_ba.hausdorff_mm) < 2e-3
    assert abs(sd_ab.chamfer_mm - sd_ba.chamfer_mm) < 2e-3


def test_asymmetric_bracket_swap_symmetry(bracket_pair, default_policy):
    base, head = bracket_pair
    diff_ab = compare_surfaces(base, head, default_policy)
    diff_ba = compare_surfaces(head, base, default_policy)

    # 8 mm hole offset: true deviation is a few mm; a mirrored/misaligned pose
    # would either cancel it (~0) or overshoot.
    assert 3.5 < diff_ab.hausdorff_mm < 7.0
    assert diff_ab.exceeded is True
    assert abs(diff_ab.hausdorff_mm - diff_ba.hausdorff_mm) < 1e-3
    assert abs(diff_ab.chamfer_mm - diff_ba.chamfer_mm) < 1e-3
    assert abs(diff_ab.hausdorff_base_to_head_mm - diff_ba.hausdorff_head_to_base_mm) < 1e-3
    assert abs(diff_ab.hausdorff_head_to_base_mm - diff_ba.hausdorff_base_to_head_mm) < 1e-3
    # The two alignment solves must be mutual inverses.
    assert np.allclose(diff_ab.rotation @ diff_ba.rotation, np.eye(3), atol=1e-3)
    assert np.allclose(diff_ba.translation, -diff_ba.rotation @ diff_ab.translation, atol=1e-2)


def test_deflection_change_on_same_geometry_has_no_false_positive():
    shape = make_plate_with_hole()
    base = _proto("b", shape)
    head = _proto("h", shape)
    coarse = _policy(deflection=0.02)
    fine = _policy(deflection=0.005)

    diff_coarse = compare_surfaces(base, head, coarse)
    mesh_coarse = base.mesh
    assert mesh_coarse is not None and mesh_coarse.deflection == pytest.approx(0.02)
    assert diff_coarse.hausdorff_mm < 0.01
    assert diff_coarse.exceeded is False

    # New deflection must invalidate the cached mesh (different tessellation,
    # same B-Rep geometry) and must not create a surface false positive.
    mesh_fine = mesh_for_prototype(base, fine.surface)
    assert mesh_fine is not mesh_coarse
    assert mesh_fine.deflection == pytest.approx(0.005)
    assert mesh_fine.vertex_count >= mesh_coarse.vertex_count

    diff_fine = compare_surfaces(base, head, fine)
    assert base.mesh is mesh_fine
    assert diff_fine.hausdorff_mm < 0.01
    assert diff_fine.exceeded is False
    assert diff_fine.tolerance_mm == pytest.approx(diff_coarse.tolerance_mm, rel=1e-9)


# ---------------------------------------------------------------------------
# tiny meshes (no tessellation, no metrics required)
# ---------------------------------------------------------------------------
def _triangle_proto(name: str, mesh: TriMesh, centroid: np.ndarray) -> Prototype:
    metrics = SimpleNamespace(
        principal_axes=np.eye(3),
        principal_moments=np.array([1.0, 2.0, 3.0]),
        centroid=centroid,
        char_size=2.0,
    )
    return Prototype(key=(9,), name=name, metrics=metrics, shape=None, mesh=mesh)


def test_single_triangle_mesh_is_safe(default_policy):
    vertices = np.array([[0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [0.0, 1.0, 0.0]])
    triangles = np.array([[0, 1, 2]], dtype=np.int64)
    mesh = TriMesh(
        vertices=vertices,
        triangles=triangles,
        deflection=default_policy.surface.deflection,
        angular_deflection=default_policy.surface.angular_deflection,
    )
    centroid = vertices.mean(axis=0)
    base = _triangle_proto("tri", mesh, centroid)
    head = _triangle_proto("tri_h", mesh, centroid)

    diff = compare_surfaces(base, head, default_policy)
    assert diff.computed and diff.aligned
    assert math.isfinite(diff.hausdorff_mm) and diff.hausdorff_mm < 1e-9
    assert math.isfinite(diff.chamfer_mm) and diff.chamfer_mm < 1e-9
    assert diff.base_vertex_distances is not None
    assert diff.base_vertex_distances.shape == (3,)
    assert diff.head_vertex_distances.shape == (3,)
    assert diff.sample_points >= 6  # both meshes' vertices are always measured
    assert diff.exceeded is False

    empty = TriMesh(vertices=np.zeros((0, 3)), triangles=np.zeros((0, 3), dtype=np.int64))
    bad_base = _triangle_proto("empty", empty, np.zeros(3))
    bad_head = _triangle_proto("empty_h", empty, np.zeros(3))
    with pytest.raises(IngestError):
        compare_surfaces(bad_base, bad_head, default_policy)
