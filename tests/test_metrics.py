"""Shape metric tests against closed-form values (volume, inertia, OBB, topology)."""

from __future__ import annotations

import math

import numpy as np
import pytest
from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder
from OCP.gp import gp_Ax1, gp_Ax2, gp_Dir, gp_Pnt, gp_Trsf

from stepdiff.ingest.metrics import compute_shape_metrics
from stepgen import make_box, make_plate_with_hole


def test_box_metrics_closed_form():
    shape = make_box(10.0, 20.0, 30.0, origin=(5.0, 2.0, 3.0))
    m = compute_shape_metrics(shape)

    assert m.volume == pytest.approx(6000.0, rel=1e-9)
    assert m.surface_area == pytest.approx(2.0 * (10.0 * 20.0 + 10.0 * 30.0 + 20.0 * 30.0), rel=1e-9)
    assert np.allclose(m.centroid, [10.0, 12.0, 18.0], atol=1e-7)
    assert np.allclose(m.aabb_min, [5.0, 2.0, 3.0], atol=1e-6)
    assert np.allclose(m.aabb_max, [15.0, 22.0, 33.0], atol=1e-6)
    assert np.allclose(np.sort(m.obb_dims), [10.0, 20.0, 30.0], atol=1e-5)
    assert m.char_size == pytest.approx(30.0, abs=1e-5)

    # Uniform box inertia: m/12 * (a^2 + b^2) about each principal axis.
    mass = 6000.0
    expected = sorted(
        [
            mass * (20.0**2 + 30.0**2) / 12.0,
            mass * (10.0**2 + 30.0**2) / 12.0,
            mass * (10.0**2 + 20.0**2) / 12.0,
        ]
    )
    assert np.allclose(np.sort(m.principal_moments), expected, rtol=1e-6)
    # Principal axes form a right-handed orthonormal triad along the box edges.
    axes = m.principal_axes
    assert np.allclose(axes.T @ axes, np.eye(3), atol=1e-6)
    # Eigenvector signs are arbitrary, so the triad may be left- or right-handed.
    assert abs(np.linalg.det(axes)) == pytest.approx(1.0, abs=1e-6)
    for col in range(3):
        assert np.max(np.abs(axes[:, col])) == pytest.approx(1.0, abs=1e-5)

    assert m.topology == {"faces": 6, "edges": 12, "shells": 1, "solids": 1, "vertices": 8}
    # sorted_obb_dims is sorted descending, so it is comparable across rotations.
    assert list(m.sorted_obb_dims) == pytest.approx([30.0, 20.0, 10.0], abs=1e-4)


def test_cylinder_metrics_volume_surface_and_inertia():
    r, h = 5.0, 12.0
    shape = BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(20.0, 15.0, -1.0), gp_Dir(0.0, 0.0, 1.0)), r, h).Shape()
    m = compute_shape_metrics(shape)

    volume = math.pi * r * r * h
    area = 2.0 * math.pi * r * r + 2.0 * math.pi * r * h
    assert m.volume == pytest.approx(volume, rel=1e-7)
    assert m.surface_area == pytest.approx(area, rel=1e-7)
    assert np.allclose(m.centroid, [20.0, 15.0, -1.0 + h / 2.0], atol=1e-7)

    # Solid cylinder principal moments: I_axis = m r^2 / 2, I_trans = m(3r^2 + h^2)/12.
    i_axis = volume * r * r / 2.0
    i_trans = volume * (3.0 * r * r + h * h) / 12.0
    expected = sorted([i_axis, i_trans, i_trans])
    assert np.allclose(np.sort(m.principal_moments), expected, rtol=1e-5)

    # The unique moment belongs to the cylinder axis (z); the other two are the
    # rotationally symmetric transverse pair, so axes are only defined up to a
    # rotation in the xy plane.
    ordered = np.argsort(m.principal_moments)
    axis_index = int(ordered[0]) if i_axis < i_trans else int(ordered[2])
    assert np.allclose(np.abs(m.principal_axes[:, axis_index]), [0.0, 0.0, 1.0], atol=1e-5)

    # OBB of a cylinder: extent 2r in every transverse direction, h along the axis.
    assert np.allclose(np.sort(m.obb_dims), [2.0 * r, 2.0 * r, h], atol=1e-4)
    # OCC splits the lateral face with a seam edge: 3 edges (2 circle rims + seam).
    assert m.topology == {"faces": 3, "edges": 3, "shells": 1, "solids": 1, "vertices": 2}


def test_plate_with_hole_volume_matches_boolean_formula():
    shape = make_plate_with_hole(hole_radius=5.0, hole_x=20.0, hole_y=15.0)
    m = compute_shape_metrics(shape)
    expected = 80.0 * 50.0 * 8.0 - math.pi * 5.0**2 * 8.0
    assert m.volume == pytest.approx(expected, rel=1e-6)
    assert m.topology["faces"] == 7  # 6 box faces + 1 cylindrical hole wall
    assert m.topology["solids"] == 1 and m.topology["shells"] == 1
    assert m.topology["edges"] == 15


def test_rigid_transform_preserves_invariants_and_moves_centroid():
    shape = make_box(10.0, 20.0, 30.0)
    base = compute_shape_metrics(shape)

    trsf = gp_Trsf()
    trsf.SetRotation(gp_Ax1(gp_Pnt(0.0, 0.0, 0.0), gp_Dir(0.0, 0.0, 1.0)), math.pi / 2.0)
    moved = BRepBuilderAPI_Transform(shape, trsf, True).Shape()
    m = compute_shape_metrics(moved)

    assert m.volume == pytest.approx(base.volume, rel=1e-9)
    assert m.surface_area == pytest.approx(base.surface_area, rel=1e-9)
    assert np.allclose(np.sort(m.obb_dims), np.sort(base.obb_dims), atol=1e-5)
    assert np.allclose(np.sort(m.principal_moments), np.sort(base.principal_moments), rtol=1e-6)
    # Rotation about +Z: local centroid (5, 10, 15) -> (-10, 5, 15).
    assert np.allclose(m.centroid, [-10.0, 5.0, 15.0], atol=1e-6)
    # AABB extents swap in x/y.
    assert np.allclose(m.aabb_max - m.aabb_min, [20.0, 10.0, 30.0], atol=1e-6)
