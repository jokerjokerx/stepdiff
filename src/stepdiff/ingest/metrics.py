"""Rigid-invariant shape fingerprint and local-frame metrics (OpenCascade 8)."""

from __future__ import annotations

import numpy as np
from OCP.Bnd import Bnd_Box
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps
from OCP.TopAbs import (
    TopAbs_EDGE,
    TopAbs_FACE,
    TopAbs_SHELL,
    TopAbs_SOLID,
    TopAbs_VERTEX,
)
from OCP.TopExp import TopExp_Explorer
from OCP.TopLoc import TopLoc_Location
from OCP.gp import gp_Trsf

from ..models import IngestError, ShapeMetrics


def _unique_count(shape, kind) -> int:  # noqa: ANN001 - OCC shape
    """Count unique sub-shapes of ``kind``.

    TopExp_Explorer visits shared sub-shapes once per occurrence (a box
    reports 24 edges and 48 vertices), so de-duplicate by TShape identity.
    """
    explorer = TopExp_Explorer(shape, kind)
    seen: set = set()
    count = 0
    while explorer.More():
        tshape = explorer.Current().TShape()
        if tshape not in seen:
            seen.add(tshape)
            count += 1
        explorer.Next()
    return count


def _bbox_arrays(shape) -> tuple[np.ndarray, np.ndarray]:  # noqa: ANN001
    box = Bnd_Box()
    try:
        BRepBndLib.Add_s(shape, box)
    except Exception as exc:  # pragma: no cover - defensive
        raise IngestError(f"failed to compute bounding box: {exc}") from exc
    if box.IsVoid():
        return np.zeros(3), np.zeros(3)
    lo = box.CornerMin()
    hi = box.CornerMax()
    return (
        np.array([lo.X(), lo.Y(), lo.Z()], dtype=float),
        np.array([hi.X(), hi.Y(), hi.Z()], dtype=float),
    )


def _gprops_center(props: GProp_GProps) -> np.ndarray:
    c = props.CentreOfMass()
    return np.array([c.X(), c.Y(), c.Z()], dtype=float)


def _gprops_matrix(props: GProp_GProps) -> np.ndarray:
    mat = props.MatrixOfInertia()
    return np.array([[mat.Value(i, j) for j in (1, 2, 3)] for i in (1, 2, 3)], dtype=float)


def _inertia_frame(matrix: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Return (ascending principal moments, axes as columns) for a 3x3 matrix."""
    try:
        evals, evecs = np.linalg.eigh(matrix)
    except np.linalg.LinAlgError:  # pragma: no cover - defensive
        evals = np.zeros(3)
        evecs = np.eye(3)
    order = np.argsort(np.abs(evals))
    return np.abs(np.asarray(evals, dtype=float))[order], np.asarray(evecs, dtype=float)[:, order]


def _projected_bbox(shape, axes: np.ndarray) -> tuple[np.ndarray, np.ndarray]:  # noqa: ANN001
    """Exact bbox extents of ``shape`` expressed in the frame of ``axes``.

    ``axes`` columns are orthonormal.  The shape is moved into that frame using
    a rigid transform whose rotation matrix is ``axes.T`` and then measured
    with ``Bnd_Box`` — no tessellation is involved.
    """
    v = axes
    trsf = gp_Trsf()
    a = v.T  # rows of the rotation matrix
    trsf.SetValues(
        float(a[0, 0]), float(a[0, 1]), float(a[0, 2]), 0.0,
        float(a[1, 0]), float(a[1, 1]), float(a[1, 2]), 0.0,
        float(a[2, 0]), float(a[2, 1]), float(a[2, 2]), 0.0,
    )
    moved = shape.Moved(TopLoc_Location(trsf))
    lo, hi = _bbox_arrays(moved)
    return lo, hi


def compute_shape_metrics(shape) -> ShapeMetrics:  # noqa: ANN001 - OCC shape
    """Compute volume/area/centroid/inertia/OBB/topology of a single B-Rep shape.

    All values are in the shape's local coordinates (already including the
    XCAF prototype label location, since ``ShapeTool.GetShape_s`` is used by
    the caller).  Units follow OpenCascade's internal millimetres.
    """
    if shape is None or shape.IsNull():
        raise IngestError("cannot compute metrics of a null shape")

    vprops = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, vprops)
    signed_volume = float(vprops.Mass())

    sprops = GProp_GProps()
    BRepGProp.SurfaceProperties_s(shape, sprops)
    surface_area = float(sprops.Mass())

    if abs(signed_volume) > 1e-9:
        volume = abs(signed_volume)
        centroid = _gprops_center(vprops)
        matrix = _gprops_matrix(vprops)
    elif surface_area > 1e-12:
        # Sheet / open shell: fall back to surface properties so that the part
        # still gets a usable (surface) centroid and second-moment tensor.
        volume = 0.0
        centroid = _gprops_center(sprops)
        matrix = _gprops_matrix(sprops)
    else:
        volume = 0.0
        centroid = np.zeros(3)
        matrix = np.zeros((3, 3))

    moments, axes = _inertia_frame(matrix)

    aabb_min, aabb_max = _bbox_arrays(shape)
    try:
        rot_min, rot_max = _projected_bbox(shape, axes)
        rot_center = (rot_min + rot_max) / 2.0
        obb_dims = rot_max - rot_min
        obb_center = axes @ rot_center
    except Exception as exc:  # pragma: no cover - defensive fallback
        raise IngestError(f"failed to compute oriented bounding box: {exc}") from exc

    return ShapeMetrics(
        volume=float(volume),
        surface_area=float(surface_area),
        centroid=centroid,
        aabb_min=aabb_min,
        aabb_max=aabb_max,
        obb_center=obb_center,
        obb_axes=axes,
        obb_dims=np.asarray(obb_dims, dtype=float),
        principal_moments=moments,
        principal_axes=axes,
        faces=_unique_count(shape, TopAbs_FACE),
        edges=_unique_count(shape, TopAbs_EDGE),
        shells=_unique_count(shape, TopAbs_SHELL),
        solids=_unique_count(shape, TopAbs_SOLID),
        vertices=_unique_count(shape, TopAbs_VERTEX),
    )
