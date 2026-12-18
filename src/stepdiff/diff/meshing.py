"""Lazy tessellation of OCC shapes into triangle meshes for L3 surface diff.

Only prototypes that actually need a surface distance comparison are meshed;
the mesh is cached on the :class:`Prototype` for the duration of a run.  The
same triangle mesh feeds the KD-tree distance queries and the offline Three.js
heat-map viewer.

The :class:`TriMesh` object also caches derived sampling data (triangle areas
and their cumulative distribution) and, when a surface comparison built one,
the exact distance accelerator for that mesh.  Derived caches are shared by
rigid copies produced by :meth:`TriMesh.transformed` because triangle areas and
connectivity do not change under a rigid transform.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np
from OCP.BRep import BRep_Tool
from OCP.BRepMesh import BRepMesh_IncrementalMesh
from OCP.TopAbs import TopAbs_FACE, TopAbs_REVERSED
from OCP.TopExp import TopExp_Explorer
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS

from ..models import IngestError, Prototype
from ..policy.config import SurfacePolicy


@dataclass
class TriMesh:
    """Triangular surface mesh of one prototype in its local frame (mm)."""

    vertices: np.ndarray  # (N, 3) float64
    triangles: np.ndarray  # (M, 3) int32, zero-based indices into vertices
    deflection: float = 0.0
    angular_deflection: float = 0.0
    # Derived caches, never part of equality/serialization:
    _area_cache: dict[str, Any] | None = field(default=None, repr=False, compare=False)
    _distance_query: Any = field(default=None, repr=False, compare=False)

    def __post_init__(self) -> None:
        vertices = np.asarray(self.vertices, dtype=float)
        if vertices.size == 0:
            vertices = np.zeros((0, 3), dtype=float)
        elif vertices.ndim != 2 or vertices.shape[1] != 3:
            raise ValueError(f"TriMesh.vertices must have shape (N, 3), got {vertices.shape}")
        triangles = np.asarray(self.triangles, dtype=np.int64)
        if triangles.size == 0:
            triangles = np.zeros((0, 3), dtype=np.int64)
        elif triangles.ndim != 2 or triangles.shape[1] != 3:
            raise ValueError(f"TriMesh.triangles must have shape (M, 3), got {triangles.shape}")
        self.vertices = np.ascontiguousarray(vertices, dtype=float)
        self.triangles = np.ascontiguousarray(triangles, dtype=np.int64)

    @property
    def vertex_count(self) -> int:
        return int(self.vertices.shape[0])

    @property
    def triangle_count(self) -> int:
        return int(self.triangles.shape[0])

    def triangle_vertices(self) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        if self.triangle_count == 0:
            empty = np.zeros((0, 3), dtype=float)
            return empty, empty.copy(), empty.copy()
        tri = self.triangles
        verts = self.vertices
        return verts[tri[:, 0]], verts[tri[:, 1]], verts[tri[:, 2]]

    def _areas(self) -> dict[str, Any]:
        """Cached triangle areas, total area and sampling CDF."""
        cache = self._area_cache
        if cache is None:
            if self.triangle_count == 0:
                areas = np.zeros(0, dtype=float)
                cdf = np.zeros(0, dtype=float)
                total = 0.0
            else:
                a, b, c = self.triangle_vertices()
                cross = np.cross(b - a, c - a)
                areas = 0.5 * np.sqrt(np.einsum("ij,ij->i", cross, cross))
                total = float(areas.sum())
                if total > 0.0 and np.isfinite(total):
                    cdf = np.cumsum(areas) / total
                    cdf[-1] = 1.0
                else:
                    total = 0.0
                    cdf = np.zeros_like(areas)
            cache = {"areas": areas, "cdf": cdf, "total": total}
            self._area_cache = cache
        return cache

    def triangle_areas(self) -> np.ndarray:
        return self._areas()["areas"].copy()

    def transformed(self, rotation: np.ndarray, translation: np.ndarray) -> "TriMesh":
        """Return a copy with vertices mapped by ``p -> R p + t``."""
        rotation = np.asarray(rotation, dtype=float)
        translation = np.asarray(translation, dtype=float)
        verts = self.vertices @ rotation.T + translation[None, :]
        return TriMesh(
            vertices=verts,
            triangles=self.triangles,
            deflection=self.deflection,
            angular_deflection=self.angular_deflection,
            _area_cache=self._area_cache,
        )


def _triangulation_node(tri, index: int, trsf) -> tuple[float, float, float]:
    p = tri.Node(index).Transformed(trsf)
    return float(p.X()), float(p.Y()), float(p.Z())


def tessellate_shape(shape, deflection: float = 0.02, angular_deflection: float = 0.25) -> TriMesh:  # noqa: ANN001
    """Tessellate an OCC shape (in its current local frame) and extract triangles."""
    if shape is None or shape.IsNull():
        raise IngestError("cannot tessellate a null shape")
    try:
        mesher = BRepMesh_IncrementalMesh(shape, float(deflection), False, float(angular_deflection), True)
        mesher.Perform()
    except Exception as exc:  # pragma: no cover - OCC error translation
        raise IngestError(f"OpenCascade tessellation failed: {exc}") from exc

    all_vertices: list[np.ndarray] = []
    all_triangles: list[np.ndarray] = []
    offset = 0

    explorer = TopExp_Explorer(shape, TopAbs_FACE)
    while explorer.More():
        face = TopoDS.Face(explorer.Current())
        loc = TopLoc_Location()
        tri = BRep_Tool.Triangulation_s(face, loc)
        explorer.Next()
        if tri is None:
            continue
        nb_tri = int(tri.NbTriangles())
        nb_nodes = int(tri.NbNodes())
        if nb_tri <= 0 or nb_nodes < 3:
            continue
        trsf = loc.Transformation()
        pts = np.empty((nb_nodes, 3), dtype=float)
        for i in range(1, nb_nodes + 1):
            p = tri.Node(i).Transformed(trsf)
            pts[i - 1, 0] = p.X()
            pts[i - 1, 1] = p.Y()
            pts[i - 1, 2] = p.Z()

        tris = np.empty((nb_tri, 3), dtype=np.int64)
        for i in range(1, nb_tri + 1):
            t = tri.Triangle(i)
            n1 = int(t.Value(1)) - 1
            n2 = int(t.Value(2)) - 1
            n3 = int(t.Value(3)) - 1
            if face.Orientation() == TopAbs_REVERSED:
                n2, n3 = n3, n2
            tris[i - 1, 0] = n1
            tris[i - 1, 1] = n2
            tris[i - 1, 2] = n3
        # Keep only non-degenerate triangles.
        p0, p1, p2 = pts[tris[:, 0]], pts[tris[:, 1]], pts[tris[:, 2]]
        area2 = np.linalg.norm(np.cross(p1 - p0, p2 - p0), axis=1)
        keep = area2 > 1e-12
        tris = tris[keep]
        if len(tris) == 0:
            continue
        all_vertices.append(pts)
        all_triangles.append(tris + offset)
        offset += nb_nodes

    if not all_triangles:
        raise IngestError("tessellation produced no triangles for a prototype shape (degenerate geometry)")
    vertices = np.vstack(all_vertices)
    triangles = np.vstack(all_triangles).astype(np.int32)
    return TriMesh(vertices=vertices, triangles=triangles, deflection=float(deflection), angular_deflection=float(angular_deflection))


def mesh_for_prototype(proto: Prototype, surface: SurfacePolicy) -> TriMesh:
    """Return the cached triangle mesh for a prototype, tessellating on demand."""
    cached = proto.mesh
    if (
        isinstance(cached, TriMesh)
        and abs(cached.deflection - float(surface.deflection)) < 1e-15
        and abs(cached.angular_deflection - float(surface.angular_deflection)) < 1e-15
    ):
        return cached
    mesh = tessellate_shape(proto.shape, deflection=surface.deflection, angular_deflection=surface.angular_deflection)
    proto.mesh = mesh
    return mesh


def sample_surface_points(mesh: TriMesh, count: int, rng: np.random.Generator) -> np.ndarray:
    """Area-weighted uniform random samples on a triangle mesh (mm).

    Sampling uses inverse-CDF selection on the cached triangle-area CDF rather
    than rebuilding ``p=areas/total`` for ``Generator.choice`` on every call.
    The distribution is identical, and repeated calls (alignment + final
    measurement) reuse the cached CDF; deterministic RNG streams therefore stay
    a pure function of ``(mesh, count, rng state)`` and do not depend on the
    order in which the two meshes are sampled.
    """
    count = int(count)
    if count <= 0 or mesh.triangle_count == 0:
        return np.zeros((0, 3), dtype=float)
    data = mesh._areas()
    total = float(data["total"])
    if total <= 1e-18:
        return np.zeros((0, 3), dtype=float)
    cdf = data["cdf"]
    n_tri = mesh.triangle_count
    idx = np.searchsorted(cdf, rng.random(count), side="right")
    np.minimum(idx, n_tri - 1, out=idx)
    a, b, c = mesh.triangle_vertices()
    u = rng.random(count)
    v = rng.random(count)
    su = np.sqrt(u)
    w0 = (1.0 - su)[:, None]
    w1 = (su * (1.0 - v))[:, None]
    w2 = (su * v)[:, None]
    return w0 * a[idx] + w1 * b[idx] + w2 * c[idx]
