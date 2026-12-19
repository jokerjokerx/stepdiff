"""Self-contained offline HTML 3D viewer.

The generated file embeds ``three.min.js`` (r147, MIT) and the JSON payload
inline, so it opens from disk with no network access.  Only prototypes that
are actually rendered are tessellated; per-vertex heat-map distances come from
the L3 :class:`SurfaceDiff` computed by the engine.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np

from ..diff.engine import DiffResult
from ..diff.meshing import TriMesh, mesh_for_prototype
from ..models import IngestError, Prototype

_ASSETS = Path(__file__).resolve().parent / "assets"
_TEMPLATE_PATH = _ASSETS / "viewer_template.html"
_THREE_PATH = _ASSETS / "three.min.js"
_DATA_PLACEHOLDER = "__STEPDIFF_DATA__"
_THREE_PLACEHOLDER = "/*__THREE_JS__*/"


def _homogeneous(rotation: np.ndarray, translation: np.ndarray) -> np.ndarray:
    matrix = np.eye(4, dtype=float)
    matrix[:3, :3] = np.asarray(rotation, dtype=float)
    matrix[:3, 3] = np.asarray(translation, dtype=float)
    return matrix


def _world_flat(matrix: np.ndarray) -> list[float]:
    return [round(float(v), 9) for v in np.asarray(matrix, dtype=float).reshape(-1)]


def _mesh_payload(
    mesh: TriMesh,
    distances: np.ndarray | None,
    cap: int,
    rng: np.random.Generator,
) -> dict[str, Any]:
    """Serialise a triangle mesh (+ optional per-vertex distances) compactly.

    When the mesh exceeds the vertex cap a deterministic random subset of
    vertices is kept and triangles referencing dropped vertices are discarded;
    distances are subset in lockstep.  This only affects the visualisation,
    never the numeric report.
    """
    vertices = np.asarray(mesh.vertices, dtype=float).reshape(-1, 3)
    triangles = np.asarray(mesh.triangles, dtype=np.int64).reshape(-1, 3)
    dist: np.ndarray | None = None
    if distances is not None:
        candidate = np.asarray(distances, dtype=float).reshape(-1)
        if candidate.shape[0] == vertices.shape[0]:
            dist = candidate
    if vertices.shape[0] > cap:
        keep = np.sort(rng.choice(vertices.shape[0], size=int(cap), replace=False))
        remap = np.full(vertices.shape[0], -1, dtype=np.int64)
        remap[keep] = np.arange(keep.size, dtype=np.int64)
        mapped = remap[triangles]
        triangles = mapped[(mapped >= 0).all(axis=1)]
        vertices = vertices[keep]
        dist = None if dist is None else dist[keep]
    payload: dict[str, Any] = {
        "positions": np.round(vertices, 4).reshape(-1).tolist(),
        "indices": triangles.reshape(-1).astype(int).tolist(),
        "distances": None if dist is None else np.round(dist, 4).tolist(),
    }
    return payload


def build_viewer_data(result: DiffResult) -> dict[str, Any]:
    """Assemble the JSON consumed by the embedded viewer JavaScript."""
    policy = result.policy
    surface_policy = policy.surface
    cap = max(64, int(surface_policy.heatmap_vertices))
    rng = np.random.default_rng(20260101)
    meshes: dict[str, dict[str, Any]] = {}
    entries: list[dict[str, Any]] = []

    def plain_mesh(kind: str, proto: Prototype | None) -> str | None:
        if proto is None:
            return None
        key = f"{kind}:{proto.proto_id}"
        if key not in meshes:
            try:
                mesh = mesh_for_prototype(proto, surface_policy)
            except IngestError:
                return None
            meshes[key] = _mesh_payload(mesh, None, cap, rng)
        return key

    def surface_tolerance(base_proto: Prototype | None, head_proto: Prototype | None) -> float:
        ref = 0.0
        if base_proto is not None and base_proto.metrics is not None:
            ref = max(ref, float(base_proto.metrics.char_size))
        if head_proto is not None and head_proto.metrics is not None:
            ref = max(ref, float(head_proto.metrics.char_size))
        return float(surface_policy.allowed(ref))

    for index, part in enumerate(result.part_reports):
        base_inst = part.pair.base
        head_inst = part.pair.head
        sf = part.surface
        world_head = _world_flat(head_inst.world)
        world_base: list[float] | None = None
        geo_base: str | None = None
        geo_head: str | None = None
        tolerance = surface_tolerance(base_inst.proto, head_inst.proto)
        maxd = 0.0

        aligned_pair = (
            part.changed
            and sf.computed
            and sf.rotation is not None
            and sf.translation is not None
            and base_inst.proto is not None
            and head_inst.proto is not None
        )
        if aligned_pair:
            try:
                base_mesh = mesh_for_prototype(base_inst.proto, surface_policy)
                head_mesh = mesh_for_prototype(head_inst.proto, surface_policy)
            except IngestError:
                base_mesh = head_mesh = None
            if base_mesh is not None and head_mesh is not None:
                rotation = np.asarray(sf.rotation, dtype=float)
                translation = np.asarray(sf.translation, dtype=float)
                tolerance = float(sf.tolerance_mm) or tolerance
                key_base = f"pair:{index}:base"
                key_head = f"pair:{index}:head"
                # Keep vertices in their prototype frame. The viewer applies
                # world_base to them, including the one L3 alignment below.
                meshes[key_base] = _mesh_payload(base_mesh, sf.base_vertex_distances, cap, rng)
                meshes[key_head] = _mesh_payload(head_mesh, sf.head_vertex_distances, cap, rng)
                geo_base, geo_head = key_base, key_head
                world_base = _world_flat(
                    np.asarray(head_inst.world, dtype=float) @ _homogeneous(rotation, translation)
                )
                embedded = (meshes[key_base]["distances"] or []) + (meshes[key_head]["distances"] or [])
                maxd = float(max(embedded)) if embedded else 0.0

        if geo_head is None and head_inst.proto is not None:
            geo_head = plain_mesh("head", head_inst.proto)

        if geo_base is None and base_inst.proto is not None:
            # Non-changed matches share the prototype geometry; only the world
            # matrix differs, so the base layer can reuse the head mesh payload.
            # Changed-but-unaligned pairs keep a separate base mesh.
            if not part.changed and geo_head is not None:
                geo_base = geo_head
            else:
                geo_base = plain_mesh("base", base_inst.proto)
            world_base = _world_flat(base_inst.world)

        entries.append(
            {
                "id": head_inst.path,
                "name": head_inst.name,
                "path": head_inst.path,
                "base_name": base_inst.name,
                "base_path": base_inst.path,
                "status": part.status,
                "flags": [key for key in ("changed", "moved", "renamed") if getattr(part, key)],
                "match_method": part.pair.method,
                "match_confidence": round(float(part.pair.confidence), 4),
                "exceeded_metrics": list(part.exceeded_metrics),
                "gate_reasons": list(part.gate_reasons),
                "geo_base": geo_base,
                "geo_head": geo_head,
                "world_base": world_base,
                "world_head": world_head,
                "tol": round(tolerance, 6),
                "maxd": round(maxd, 6),
                "surface": {
                    "computed": bool(sf.computed),
                    "identical": bool(sf.identical),
                    "hausdorff_mm": round(float(sf.hausdorff_mm), 6),
                    "tolerance_mm": round(float(tolerance), 6),
                    "exceeded": bool(sf.exceeded),
                    "chamfer_mm": round(float(sf.chamfer_mm), 6),
                },
            }
        )

    for inst in result.alignment.added:
        entries.append(
            {
                "id": inst.path,
                "name": inst.name,
                "path": inst.path,
                "base_name": "",
                "base_path": "",
                "status": "added",
                "flags": ["added"],
                "match_method": "bom+",
                "match_confidence": 0.0,
                "exceeded_metrics": [],
                "gate_reasons": [],
                "geo_base": None,
                "geo_head": plain_mesh("head", inst.proto),
                "world_base": None,
                "world_head": _world_flat(inst.world),
                "tol": 0.0,
                "maxd": 0.0,
                "surface": None,
            }
        )

    for inst in result.alignment.removed:
        entries.append(
            {
                "id": inst.path,
                "name": inst.name,
                "path": inst.path,
                "base_name": inst.name,
                "base_path": inst.path,
                "status": "removed",
                "flags": ["removed"],
                "match_method": "bom-",
                "match_confidence": 0.0,
                "exceeded_metrics": [],
                "gate_reasons": [],
                "geo_base": plain_mesh("base", inst.proto),
                "geo_head": None,
                "world_base": _world_flat(inst.world),
                "world_head": None,
                "tol": 0.0,
                "maxd": 0.0,
                "surface": None,
            }
        )

    return {"meshes": meshes, "parts": entries}


def render_html(result: DiffResult) -> str:
    """Return the complete single-file HTML document as a string."""
    template = _TEMPLATE_PATH.read_text(encoding="utf-8")
    three_js = _THREE_PATH.read_text(encoding="utf-8")
    payload = {"report": result.report, "view": build_viewer_data(result)}
    data_json = _json_for_script(payload)
    html = template.replace(_THREE_PLACEHOLDER, three_js, 1)
    html = html.replace(_DATA_PLACEHOLDER, data_json, 1)
    return html


def _json_for_script(value: Any) -> str:
    """Serialise JSON so it is inert inside an HTML ``<script>`` data block.

    Escaping ``<``/``>``/``&`` (as JSON ``\\uXXXX`` escapes) prevents a part
    name or file path from closing the ``<script>`` element or opening an HTML
    comment (``<!--``), and escaping U+2028/U+2029 keeps the payload valid for
    older JavaScript parsers.
    """
    text = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return (
        text.replace("&", "\\u0026")
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def write_html_report(result: DiffResult, path: str | Path) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(render_html(result), encoding="utf-8")
    return target
