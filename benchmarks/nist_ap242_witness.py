"""Replay fixed NIST #08/#10 surface diagnostics from the published STEP archive.

No network or geometry export. The input ZIP is verified and only five members
are read. Run with the package and dependency pins in docs/verification/nist-ftc-stc.md.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import tempfile
from zipfile import ZipFile

import numpy as np
from OCP.Bnd import Bnd_Box
from OCP.BRep import BRep_Builder
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeVertex
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepClass3d import BRepClass3d_SolidClassifier
from OCP.BRepExtrema import BRepExtrema_DistShapeShape
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps
from OCP.IFSelect import IFSelect_RetDone
from OCP.STEPControl import STEPControl_Reader
from OCP.TopAbs import TopAbs_EDGE, TopAbs_FACE, TopAbs_SHELL, TopAbs_SOLID, TopAbs_VERTEX
from OCP.TopExp import TopExp
from OCP.TopoDS import TopoDS_Compound
from OCP.collections import IndexedMap_TopoDS_Shape_TopTools_ShapeMapHasher
from OCP.gp import gp_Pnt

from stepdiff.diff import surface
from stepdiff.ingest import ingest_step, quiet_ocp_success
from stepdiff.policy import Policy


ZIP_SHA256 = "8fa78429e6d8d9b0d7681d223b6aa9ec98c3772185c55b1a0e3679b21c181911"
ROOT = "NIST-PMI-STEP-Files/"
PAIRS = (
    ("08", "nist_ftc_08_asme1_ap242-e2.stp", "nist_stc_08_asme1_ap242-e3.stp"),
    ("10", "nist_ftc_10_asme1_ap242-e2.stp", "nist_stc_10_asme1_ap242-e2.stp"),
)
AP203 = "AP203 geometry only/nist_ftc_10_asme1_rb.stp"


def members(shape, kind):
    index = IndexedMap_TopoDS_Shape_TopTools_ShapeMapHasher()
    TopExp.MapShapes_s(shape, kind, index)
    return [index.FindKey(i) for i in range(1, index.Extent() + 1)]


def direct_solid(path):
    with quiet_ocp_success():
        reader = STEPControl_Reader()  # Not the project's XCAF instance walk.
        if reader.ReadFile(str(path)) != IFSelect_RetDone or reader.TransferRoots() == 0:
            raise ValueError(f"cannot transfer {path.name}")
    solids = members(reader.OneShape(), TopAbs_SOLID)
    if len(solids) != 1:
        raise ValueError(f"{path.name}: expected exactly one ordinary STEP solid")
    return solids[0]


def solid_stats(shape):
    volume, area = GProp_GProps(), GProp_GProps()
    BRepGProp.VolumeProperties_s(shape, volume, 1e-9, True, False)
    BRepGProp.SurfaceProperties_s(shape, area, 1e-9, False)
    bounds = Bnd_Box()
    BRepBndLib.AddOptimal_s(shape, bounds, False, False)  # analytic B-rep, not tessellation
    lo, hi = np.array(bounds.CornerMin().Coord()), np.array(bounds.CornerMax().Coord())
    center = np.array(volume.CentreOfMass().Coord())
    counts = [len(members(shape, k)) for k in (TopAbs_SOLID, TopAbs_SHELL, TopAbs_FACE, TopAbs_EDGE, TopAbs_VERTEX)]
    print("  valid / counts (solid shell face edge vertex):", BRepCheck_Analyzer(shape).IsValid(), counts)
    print("  volume mm³ / area mm²:", volume.Mass(), area.Mass())
    print("  bbox min/max/world volume centroid mm:", lo.tolist(), hi.tolist(), center.tolist())
    return (lo + hi) / 2, hi - lo, center


def boundary(solid):
    shell = TopoDS_Compound()
    builder = BRep_Builder()
    builder.MakeCompound(shell)
    for face in members(solid, TopAbs_FACE):
        builder.Add(shell, face)
    return shell  # exclude solid interiors from the distance calculation


def exact_distance(point, shell):
    query = BRepBuilderAPI_MakeVertex(gp_Pnt(*point)).Vertex()
    distance = BRepExtrema_DistShapeShape(query, shell)
    if not distance.IsDone():
        raise ValueError("exact boundary distance unavailable")
    return distance.Value()


def xcaf_proto(path):
    solids = [p for p in ingest_step(path).instances if p.proto.metrics.solids == 1]
    if len(solids) != 1 or not np.allclose(solids[0].world, np.eye(4), rtol=0, atol=1e-12):
        raise ValueError(f"{path.name}: expected one solid occurrence with the recorded identity placement")
    return solids[0].proto


def pair(path_a, path_b, reference):
    solid_a, solid_b = direct_solid(path_a), direct_solid(path_b)
    bbox_a, dimensions_a, centroid_a = solid_stats(solid_a)
    bbox_b, _dimensions_b, centroid_b = solid_stats(solid_b)
    policy = Policy.load(None)
    diff = surface.compare_surfaces(xcaf_proto(path_a), xcaf_proto(path_b), policy)
    meshes = (diff.base_mesh, diff.head_mesh)
    queries = [surface._mesh_query(m) for m in meshes]
    points = [
        np.vstack((m.vertices, surface.sample_surface_points(
            m, policy.surface.sample_points, np.random.default_rng(surface._DIST_SEED)
        )))
        for m in meshes
    ]
    refs = [surface._alignment_ref_points(m) for m in meshes]
    shell_a, shell_b = boundary(solid_a), boundary(solid_b)
    candidates = (
        ("reported", diff.rotation, diff.translation),
        ("bbox centers, translation only", np.eye(3), bbox_b - bbox_a),
        ("volume centroids, translation only", np.eye(3), centroid_b - centroid_a),
    )
    witnesses = []
    for name, rotation, translation in candidates:
        def distances(p, q):
            return queries[1].distance_many(p @ rotation.T + translation), queries[0].distance_many(
                (q - translation) @ rotation
            )

        distances_a, distances_b = distances(*points)
        ref_max = max(d.max() for d in distances(*refs))
        dense = np.concatenate((distances_a, distances_b))
        degrees = np.degrees(np.arccos(np.clip((np.trace(rotation) - 1) / 2, -1, 1)))
        print(" ", name, "rotation degrees / translation mm:", float(degrees), translation.tolist())
        print("    points / max mm / p95 mm:", len(dense), dense.max(), np.quantile(dense, 0.95),
              "ref points / ref max mm:", [len(r) for r in refs], ref_max)

        if name == "reported":
            # Replay the three most divergent forward samples separated by at
            # least 1 mm in the original FTC coordinates. Test the same points
            # at the other poses and, for #10, in the geometry-only export.
            for i in np.argsort(-distances_a, kind="stable"):
                point = points[0][i]
                if all(np.linalg.norm(point - prior) >= 1 for prior in witnesses):
                    witnesses.append(point)
                if len(witnesses) == 3:
                    break
            print("    witnesses FTC XYZ mm:", [p.tolist() for p in witnesses])
            print("    own exact boundary mm:", [exact_distance(p, shell_a) for p in witnesses])
        moved = [p @ rotation.T + translation for p in witnesses]
        print("    exact target boundary mm:", [exact_distance(p, shell_b) for p in moved])
        print("    first witness target classification:",
              BRepClass3d_SolidClassifier(solid_b, gp_Pnt(*moved[0]), 1e-7).State().name)

    if reference:
        print("  optional AP203 geometry-only FTC10:")
        ref_solid = direct_solid(reference)
        ref_bbox, ref_dimensions, _ = solid_stats(ref_solid)
        if np.max(np.abs(dimensions_a - ref_dimensions)) > 1e-3:
            raise ValueError("unexpected AP203 outer dimensions; cannot interpret direct witness registration")
        ref_shell = boundary(ref_solid)
        print("    exact AP203 distances at same witnesses:",
              [exact_distance(p + ref_bbox - bbox_a, ref_shell) for p in witnesses])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path, help="official nist-pmi-step-files ZIP")
    archive = parser.parse_args().archive
    with archive.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != ZIP_SHA256:
            raise ValueError("unexpected NIST archive SHA-256; see the pinned data in docs/verification/")
    print(json.dumps({"archive_sha256": ZIP_SHA256, "units": "mm", "method": "OCCT direct solid and pinned sample poses"}))
    with tempfile.TemporaryDirectory(prefix="stepdiff-nist-witness-") as tmp, ZipFile(archive) as z:
        def read(member):
            target = Path(tmp) / Path(member).name
            target.write_bytes(z.read(ROOT + member))
            print(" ", member, hashlib.sha256(target.read_bytes()).hexdigest())
            return target

        for case, a, b in PAIRS:
            print("CASE", case, flush=True)
            pair(read(a), read(b), read(AP203) if case == "10" else None)


if __name__ == "__main__":
    main()
