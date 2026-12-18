"""Programmatic STEP / XCAF fixture builders for the synthetic truth tests.

Everything here is built from OpenCascade primitives with the same
``cadquery-ocp`` wheel the product uses; no checked-in binary fixtures.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from OCP.BRepAlgoAPI import BRepAlgoAPI_Cut
from OCP.BRepFilletAPI import BRepFilletAPI_MakeFillet
from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox, BRepPrimAPI_MakeCylinder
from OCP.IFSelect import IFSelect_ReturnStatus
from OCP.Interface import Interface_Static
from OCP.STEPCAFControl import STEPCAFControl_Reader, STEPCAFControl_Writer
from OCP.STEPControl import STEPControl_AsIs
from OCP.TCollection import TCollection_ExtendedString
from OCP.TDataStd import TDataStd_Name
from OCP.TDocStd import TDocStd_Document
from OCP.TopAbs import TopAbs_EDGE
from OCP.TopExp import TopExp_Explorer
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS
from OCP.XCAFDoc import XCAFDoc_DocumentTool
from OCP.gp import gp_Ax1, gp_Ax2, gp_Dir, gp_Pnt, gp_Trsf, gp_Vec


# ---------------------------------------------------------------------------
# Shapes
# ---------------------------------------------------------------------------
def make_box(dx: float = 80.0, dy: float = 50.0, dz: float = 8.0, origin: tuple[float, float, float] = (0.0, 0.0, 0.0)):
    return BRepPrimAPI_MakeBox(gp_Pnt(*origin), float(dx), float(dy), float(dz)).Shape()


def make_plate_with_hole(
    hole_radius: float = 5.0,
    hole_x: float = 20.0,
    hole_y: float = 15.0,
    dx: float = 80.0,
    dy: float = 50.0,
    dz: float = 8.0,
):
    """Rectangular plate with a through-hole (boolean cut)."""
    box = make_box(dx, dy, dz)
    cylinder = BRepPrimAPI_MakeCylinder(
        gp_Ax2(gp_Pnt(float(hole_x), float(hole_y), -1.0), gp_Dir(0, 0, 1)),
        float(hole_radius),
        float(dz) + 2.0,
    ).Shape()
    cut = BRepAlgoAPI_Cut(box, cylinder)
    cut.Build()
    return cut.Shape()


def make_filleted_plate(
    fillet_radius: float = 2.0,
    dx: float = 80.0,
    dy: float = 50.0,
    dz: float = 8.0,
):
    """Plate with every edge filleted; changing the radius gives a smooth tweak."""
    box = make_box(dx, dy, dz)
    maker = BRepFilletAPI_MakeFillet(box)
    explorer = TopExp_Explorer(box, TopAbs_EDGE)
    while explorer.More():
        maker.Add(float(fillet_radius), TopoDS.Edge(explorer.Current()))
        explorer.Next()
    return maker.Shape()


def make_filleted_plate_with_hole(
    fillet_radius: float = 2.0,
    hole_radius: float = 5.0,
    dx: float = 80.0,
    dy: float = 50.0,
    dz: float = 8.0,
):
    """Filleted plate with a small centred through-hole (chamfer/fillet tweak case)."""
    plate = make_plate_with_hole(hole_radius=hole_radius, hole_x=dx / 2, hole_y=dy / 2, dx=dx, dy=dy, dz=dz)
    maker = BRepFilletAPI_MakeFillet(plate)
    explorer = TopExp_Explorer(plate, TopAbs_EDGE)
    # Only the 12 straight outer box edges: skip the two circular hole edges.
    while explorer.More():
        edge = TopoDS.Edge(explorer.Current())
        explorer.Next()
        if _is_circular_edge(edge):
            continue
        try:
            maker.Add(float(fillet_radius), edge)
        except Exception:  # pragma: no cover - defensive against shared-edge naming
            pass
    return maker.Shape()


def _is_circular_edge(edge) -> bool:
    from OCP.BRepAdaptor import BRepAdaptor_Curve
    from OCP.GeomAbs import GeomAbs_Circle

    try:
        return BRepAdaptor_Curve(edge).GetType() == GeomAbs_Circle
    except Exception:
        return False


# ---------------------------------------------------------------------------
# Locations
# ---------------------------------------------------------------------------
def loc_identity() -> TopLoc_Location:
    return TopLoc_Location()


def loc_translate(dx: float, dy: float, dz: float) -> TopLoc_Location:
    trsf = gp_Trsf()
    trsf.SetTranslation(gp_Vec(float(dx), float(dy), float(dz)))
    return TopLoc_Location(trsf)


def loc_rotate(axis: tuple[float, float, float], degrees: float, origin: tuple[float, float, float] = (0.0, 0.0, 0.0)) -> TopLoc_Location:
    trsf = gp_Trsf()
    trsf.SetRotation(gp_Ax1(gp_Pnt(*origin), gp_Dir(*axis)), math.radians(float(degrees)))
    return TopLoc_Location(trsf)


# ---------------------------------------------------------------------------
# Assembly tree -> XCAF document -> STEP file
# ---------------------------------------------------------------------------
@dataclass
class Node:
    """One assembly component.

    ``shape`` marks a leaf part; ``children`` marks a sub-assembly.  ``loc`` is
    the component placement relative to its parent.  ``reuse`` shares one XCAF
    prototype label between several instances (same name/shape, different loc).
    """

    name: str
    shape: Any = None
    children: list["Node"] = field(default_factory=list)
    loc: Any = None
    reuse: str | None = None


def build_document(root_name: str, children: list[Node]) -> TDocStd_Document:
    doc = TDocStd_Document(TCollection_ExtendedString("MDTV-XCAF"))
    st = XCAFDoc_DocumentTool.ShapeTool_s(doc.Main())
    root = st.NewShape()
    TDataStd_Name.Set_s(root, TCollection_ExtendedString(root_name))
    prototypes: dict[str, Any] = {}

    def set_name(label: Any, name: str) -> None:
        TDataStd_Name.Set_s(label, TCollection_ExtendedString(name))

    def add(node: Node, parent: Any) -> None:
        loc = node.loc if node.loc is not None else TopLoc_Location()
        if node.reuse is not None and node.reuse in prototypes:
            # A component instance pointing at the already-defined prototype.
            st.AddComponent(parent, prototypes[node.reuse], loc)
            return
        if node.children:
            label = st.NewShape()
            set_name(label, node.name)
            if node.reuse is not None:
                prototypes[node.reuse] = label
            for child in node.children:
                add(child, label)
        else:
            if node.shape is None:
                raise ValueError(f"leaf node {node.name!r} has neither shape nor children")
            label = st.AddShape(node.shape, False)
            set_name(label, node.name)
            if node.reuse is not None:
                prototypes[node.reuse] = label
        st.AddComponent(parent, label, loc)

    for child in children:
        add(child, root)
    st.UpdateAssemblies()
    return doc


def write_step(doc: TDocStd_Document, path: str | Path, unit: str = "MM") -> Path:
    """Write an XCAF document as STEP AP214 with a chosen length unit."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    unit = unit.upper()
    Interface_Static.SetCVal_s("write.step.unit", unit)
    from stepdiff.ingest.ocp_log import quiet_ocp_success

    try:
        with quiet_ocp_success():
            writer = STEPCAFControl_Writer()
            writer.SetNameMode(True)
            if not writer.Transfer(doc, STEPControl_AsIs):
                raise RuntimeError("STEP transfer failed")
            status = writer.Write(str(target))
            if status != IFSelect_ReturnStatus.IFSelect_RetDone:
                raise RuntimeError(f"STEP write failed for {target}: {status}")
    finally:
        Interface_Static.SetCVal_s("write.step.unit", "MM")
    return target


def emit_step(path: str | Path, children: list[Node], root: str = "TopAsm", unit: str = "MM") -> Path:
    """Build the XCAF tree and write it as a STEP file."""
    return write_step(build_document(root, children), path, unit=unit)


def roundtrip_step(src: str | Path, dst: str | Path, unit: str = "MM") -> Path:
    """Read a STEP file through XCAF (a CAD re-export) and write it again."""
    reader = STEPCAFControl_Reader()
    reader.SetNameMode(True)
    status = reader.ReadFile(str(src))
    if status != IFSelect_ReturnStatus.IFSelect_RetDone:
        raise RuntimeError(f"STEP read failed for {src}: {status}")
    doc = TDocStd_Document(TCollection_ExtendedString("MDTV-XCAF"))
    if not reader.Transfer(doc):
        raise RuntimeError(f"STEP transfer failed for {src}")
    return write_step(doc, dst, unit=unit)
