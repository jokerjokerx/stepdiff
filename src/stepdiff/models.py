"""Plain data models shared by the ingest, diff, policy and reporter layers.

All coordinates are millimetres, all volumes mm^3, areas mm^2 and principal
moments of inertia mm^5.  Matrices use the column-vector convention so that a
rigid transform is ``p_world = R @ p_local + t``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np

from . import SCHEMA_VERSION, TOOL_NAME, TOOL_VERSION  # public compatibility re-exports


class StepDiffError(Exception):
    """Base class for stepdiff errors."""


class IngestError(StepDiffError):
    """Raised when a STEP file cannot be parsed or has no usable geometry."""


class PolicyError(StepDiffError):
    """Raised when a policy TOML file is malformed."""


@dataclass
class SourceInfo:
    """Metadata harvested from the Part 21 envelope and the XCAF document."""

    path: str = ""
    size_bytes: int = 0
    sha256: str = ""
    canonical_hash: str = ""
    schema: str = ""
    header: dict[str, Any] = field(default_factory=dict)
    length_unit: str = "MM"
    length_unit_scale_mm: float = 1.0
    root_names: list[str] = field(default_factory=list)
    entity_count: int = 0
    warnings: list[str] = field(default_factory=list)


@dataclass
class ShapeMetrics:
    """Rigid-invariant fingerprints plus local-frame attributes of one B-Rep shape."""

    volume: float
    surface_area: float
    centroid: np.ndarray  # local volume centroid (mm)
    aabb_min: np.ndarray  # local axis-aligned bounding box
    aabb_max: np.ndarray
    obb_center: np.ndarray  # local oriented bounding box centre (mm)
    obb_axes: np.ndarray  # (3, 3), columns are unit axes
    obb_dims: np.ndarray  # (3,) full extents along columns of obb_axes
    principal_moments: np.ndarray  # (3,) ascending central inertia eigenvalues (mm^5)
    principal_axes: np.ndarray  # (3, 3), columns = principal inertia axes
    faces: int = 0
    edges: int = 0
    shells: int = 0
    solids: int = 0
    vertices: int = 0

    @property
    def char_size(self) -> float:
        """Characteristic size: largest oriented bounding-box extent (mm)."""
        return float(np.max(self.obb_dims)) if self.obb_dims.size else 0.0

    @property
    def sorted_obb_dims(self) -> np.ndarray:
        """OBB extents sorted descending; invariant to axis relabelling."""
        return np.sort(np.asarray(self.obb_dims, dtype=float))[::-1]

    @property
    def topology(self) -> dict[str, int]:
        return {
            "faces": int(self.faces),
            "edges": int(self.edges),
            "shells": int(self.shells),
            "solids": int(self.solids),
            "vertices": int(self.vertices),
        }


@dataclass
class Prototype:
    """A unique B-Rep definition (XCAF shape label) shared by instances."""

    key: tuple[int, ...]
    name: str
    metrics: ShapeMetrics
    shape: Any = None  # OCC TopoDS_Shape, kept for lazy tessellation only
    mesh: Any = None  # lazy TriMesh (stepdiff.ingest.metrics.TriMesh)

    @property
    def proto_id(self) -> str:
        return "p" + ":".join(str(int(t)) for t in self.key)


@dataclass
class PartInstance:
    """One placed occurrence of a prototype in an assembly."""

    path: str
    name: str
    path_parts: tuple[str, ...]
    prototype_key: tuple[int, ...]
    world: np.ndarray  # (4, 4) row-major rigid transform
    proto: Prototype | None = None  # resolved back-reference, not serialized

    @property
    def world_centroid(self) -> np.ndarray:
        if self.proto is None:
            return np.zeros(3)
        return self.world[:3, :3] @ self.proto.metrics.centroid + self.world[:3, 3]

    @property
    def world_rotation(self) -> np.ndarray:
        return self.world[:3, :3]


@dataclass
class Model:
    """Result of ingesting one STEP file."""

    source: SourceInfo
    prototypes: dict[tuple[int, ...], Prototype] = field(default_factory=dict)
    instances: list[PartInstance] = field(default_factory=list)

    def resolve(self) -> None:
        """Attach prototype back-references to every instance."""
        for inst in self.instances:
            inst.proto = self.prototypes.get(inst.prototype_key)

    def prototype_of(self, inst: PartInstance) -> Prototype:
        proto = self.prototypes.get(inst.prototype_key)
        if proto is None:
            raise IngestError(f"instance {inst.path!r} references unknown prototype {inst.prototype_key}")
        return proto
