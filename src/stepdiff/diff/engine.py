"""Diff engine: align BOMs, measure every matched pair, evaluate the gate."""

from __future__ import annotations

import re
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any

import numpy as np

from ..models import (
    SCHEMA_VERSION,
    TOOL_NAME,
    TOOL_VERSION,
    Model,
    PartInstance,
    PolicyError,
    ShapeMetrics,
    StepDiffError,
)
from ..policy.config import Policy
from .alignment import AlignmentResult, MatchedPair, align_models
from .surface import SurfaceDiff, compare_surfaces

_METRIC_UNITS = {
    "volume": "mm^3",
    "surface_area": "mm^2",
    "obb_dims": "mm",
    "principal_moments": "mm^5",
    "hausdorff": "mm",
}


def _r6(value: float, digits: int = 6) -> float:
    """Round for JSON while keeping every value finite."""
    v = float(value)
    if not np.isfinite(v):
        return 0.0
    return round(v, digits)


def _finite_or_none(value: float | None, digits: int = 9) -> float | None:
    if value is None:
        return None
    v = float(value)
    if not np.isfinite(v):
        return None
    return round(v, digits)


_AUTO_SUFFIX_RE = re.compile(r"#[0-9]+")


def _rename_identity(inst: PartInstance) -> str:
    """Stable path used for rename detection.

    Ingest disambiguates duplicate sibling names with ``#1``, ``#2`` ... in
    centroid order, while ``inst.name`` stays unsuffixed.  Strip only such
    synthetic suffixes; a literal user name ending in ``#1`` has
    ``leaf == name`` and keeps its path unchanged.
    """
    parent, sep, leaf = inst.path.rpartition("/")
    name = inst.name
    if leaf != name and name and leaf.startswith(name):
        if _AUTO_SUFFIX_RE.fullmatch(leaf[len(name):]):
            return f"{parent}{sep}{name}"
    return inst.path


def _vertex_chirality_signature(proto) -> float | None:
    """Signed, rigid-invariant pseudo-scalar that separates a shape from its mirror.

    The volume, surface area, sorted OBB extents, principal moments and
    topology are all reflection-invariant, so a mirrored part can pass every
    rigid invariant while being geometrically different.  The signed third
    moment of the B-Rep vertices in the principal frame,
    ``mean((p-c).e1 * (p-c).e2 * (p-c).e3) / char_size**3`` with
    ``e3 = normalize(cross(e1, e2))``, flips sign under a reflection and is
    unchanged under proper rotations and eigenvector sign flips.  Returns
    ``None`` when no B-Rep shape or principal frame is available.
    """
    shape = getattr(proto, "shape", None)
    if shape is None:
        return None
    try:
        from OCP.BRep import BRep_Tool
        from OCP.TopAbs import TopAbs_VERTEX
        from OCP.TopExp import TopExp_Explorer
        from OCP.TopoDS import TopoDS
    except ImportError:  # pragma: no cover - OCP is a hard runtime dependency
        return None
    metrics = proto.metrics
    axes = np.asarray(metrics.principal_axes, dtype=float)
    if axes.shape != (3, 3):
        return None
    e1 = axes[:, 0]
    e2 = axes[:, 1]
    n1 = float(np.linalg.norm(e1))
    n2 = float(np.linalg.norm(e2))
    if n1 <= 1e-15 or n2 <= 1e-15:
        return None
    e1 = e1 / n1
    e2 = e2 / n2
    e3 = np.cross(e1, e2)
    n3 = float(np.linalg.norm(e3))
    if n3 <= 1e-15:
        return None
    e3 = e3 / n3
    centroid = np.asarray(metrics.centroid, dtype=float)
    size = float(metrics.char_size)
    if size <= 1e-15:
        return None
    total = 0.0
    count = 0
    explorer = TopExp_Explorer(shape, TopAbs_VERTEX)
    while explorer.More():
        vertex = TopoDS.Vertex(explorer.Current())
        pnt = BRep_Tool.Pnt_s(vertex)
        v = np.array([pnt.X(), pnt.Y(), pnt.Z()], dtype=float) - centroid
        total += float(v @ e1) * float(v @ e2) * float(v @ e3)
        count += 1
        explorer.Next()
    if count == 0:
        # No unique vertices to build a signed volume from: fail closed so the
        # identical fast path is not trusted. The caller treats None as "run
        # the full L3 surface comparison" instead of accepting signature 0.
        return None
    return total / (count * size**3)


@dataclass
class MetricDelta:
    name: str
    gated: bool
    exceeded: bool
    tolerance: float | None
    channels: list[dict] = field(default_factory=list)
    unit: str = ""

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "unit": self.unit,
            "gated": bool(self.gated),
            "exceeded": bool(self.exceeded),
            "tolerance": None if self.tolerance is None else _r6(self.tolerance),
            "channels": self.channels,
        }


def _channel(label: str, base: float, head: float, tolerance: float) -> dict:
    delta = float(head) - float(base)
    exceeded = bool(abs(delta) > tolerance + 1e-12)
    rel = (delta / abs(base)) if abs(base) > 1e-15 else (0.0 if abs(delta) <= 1e-15 else None)
    return {
        "label": label,
        "base": _r6(base),
        "head": _r6(head),
        "delta": _r6(delta),
        "rel": _finite_or_none(rel),
        "tolerance": _r6(tolerance),
        "exceeded": exceeded,
    }


def _scalar_metric(name: str, base: float, head: float, tol: float, gated: bool, unit: str) -> MetricDelta:
    ch = _channel("value", base, head, tol)
    return MetricDelta(
        name=name, gated=bool(gated), exceeded=ch["exceeded"], tolerance=float(tol), channels=[ch], unit=unit
    )


def _vector_metric(
    name: str,
    base_vals: np.ndarray,
    head_vals: np.ndarray,
    tol_abs: float,
    tol_rel: float,
    gated: bool,
    unit: str,
) -> MetricDelta:
    chans: list[dict] = []
    for i, (bv, hv) in enumerate(zip(base_vals, head_vals)):
        tol = max(float(tol_abs), float(tol_rel) * max(abs(float(bv)), abs(float(hv))))
        chans.append(_channel(f"{name}[{i + 1}]", float(bv), float(hv), tol))
    exceeded = any(c["exceeded"] for c in chans)
    return MetricDelta(
        name=name,
        gated=bool(gated),
        exceeded=exceeded,
        tolerance=max((c["tolerance"] for c in chans), default=None),
        channels=chans,
        unit=unit,
    )


def _metric_reason(metric: MetricDelta, part_name: str, head_path: str) -> str:
    unit = _METRIC_UNITS.get(metric.name, metric.unit or "")
    worst = None
    worst_ratio = -1.0
    for c in metric.channels:
        if not c["exceeded"]:
            continue
        ratio = abs(c["delta"]) / max(c["tolerance"], 1e-15)
        if ratio > worst_ratio:
            worst_ratio = ratio
            worst = c
    if worst is None:
        worst = metric.channels[0] if metric.channels else {"label": "value", "base": 0.0, "head": 0.0, "delta": 0.0, "tolerance": 0.0}
    label = "" if (len(metric.channels) == 1 and worst["label"] == "value") else f" {worst['label']}"
    return (
        f"{metric.name}{label} drift on {part_name} ({head_path}): "
        f"{worst['base']:.4f} → {worst['head']:.4f} {unit} (Δ {worst['delta']:+.4f} > tolerance {worst['tolerance']:.4f})"
    )


def _placement_delta(pair: MatchedPair, policy: Policy) -> dict:
    b, h = pair.base, pair.head
    rb, tb = b.world[:3, :3], b.world[:3, 3]
    rh, th = h.world[:3, :3], h.world[:3, 3]
    # Rigid placement change only. Track the BASE prototype's local volume
    # centroid as a fixed material point through both instance poses. Taking
    # the difference of the two *world* centroids would mix geometry-edit
    # centroid drift into the translation: an in-place feature edit with an
    # identical instance world matrix shifts the volume centroid even though
    # the assembly placement did not move (false moved/translation). For
    # unchanged geometry this equals the old world-centroid delta; only
    # geometry edits no longer masquerade as rigid relocation.
    c_ref = b.proto.metrics.centroid if b.proto is not None else np.zeros(3)
    p_base = rb @ c_ref + tb
    p_head_pose = rh @ c_ref + th
    translation = float(np.linalg.norm(p_head_pose - p_base))
    rel = rb.T @ rh
    c = (float(np.trace(rel)) - 1.0) / 2.0
    rotation = float(np.degrees(np.arccos(np.clip(c, -1.0, 1.0))))
    moved = bool(
        translation > policy.placement.translation_mm + 1e-9
        or rotation > policy.placement.rotation_deg + 1e-9
    )
    return {
        "translation_mm": _r6(translation),
        "rotation_deg": _r6(rotation),
        "moved": moved,
        "translation_tolerance_mm": float(policy.placement.translation_mm),
        "rotation_tolerance_deg": float(policy.placement.rotation_deg),
    }


def _rigid_invariants_equal(
    bm: ShapeMetrics, hm: ShapeMetrics, topo_b: dict, topo_h: dict
) -> bool:
    """True when geometry is numerically identical (fast path: skip L3 meshing).

    Requirements are deliberately tighter than any tolerance: re-exports of the
    same part differ only by float round-off (~1e-12 relative), and the local
    frame centroid is included so that a moved feature (which usually shifts
    the volume centroid) breaks the fast path and gets a real L3 measurement.
    """
    if topo_b != topo_h:
        return False

    def close(a: float, b: float, rel: float = 1e-8, abs_: float = 1e-9) -> bool:
        return abs(float(a) - float(b)) <= max(abs_, rel * max(abs(float(a)), abs(float(b))))

    if not close(bm.volume, hm.volume):
        return False
    if not close(bm.surface_area, hm.surface_area):
        return False
    if not np.allclose(bm.sorted_obb_dims, hm.sorted_obb_dims, rtol=1e-8, atol=1e-6):
        return False
    if not np.allclose(
        np.sort(bm.principal_moments), np.sort(hm.principal_moments), rtol=1e-8, atol=1e-9
    ):
        return False
    if not np.allclose(bm.centroid, hm.centroid, rtol=0.0, atol=1e-6):
        return False
    return True


def _rigid_summary(metrics: ShapeMetrics) -> dict:
    return {
        "volume": _r6(metrics.volume),
        "surface_area": _r6(metrics.surface_area),
        "obb_dims": [_r6(v) for v in metrics.sorted_obb_dims],
        "principal_moments": [_r6(v) for v in np.sort(metrics.principal_moments)],
        "centroid": [_r6(v) for v in metrics.centroid],
        "char_size": _r6(metrics.char_size),
    }


@dataclass
class PartReport:
    pair: MatchedPair
    metrics: dict[str, MetricDelta]
    topology_base: dict
    topology_head: dict
    topology_changed: bool
    placement: dict
    surface: SurfaceDiff
    renamed: bool
    moved: bool
    changed: bool
    status: str
    exceeded_metrics: list[str]
    gate_reasons: list[str]

    def to_dict(self) -> dict:
        base = self.pair.base
        head = self.pair.head
        bp = base.proto
        hp = head.proto
        return {
            "id": head.path,
            "name": head.name,
            "base_name": base.name,
            "base_path": base.path,
            "head_path": head.path,
            "base_prototype": bp.proto_id if bp else "",
            "head_prototype": hp.proto_id if hp else "",
            "match_method": self.pair.method,
            "match_confidence": _r6(self.pair.confidence),
            "l2": (
                None
                if self.pair.l2_cost is None
                else {
                    "cost": _r6(self.pair.l2_cost),
                    "channels": {k: _r6(v) for k, v in self.pair.l2_channels.items()},
                }
            ),
            "l3_iou": None if self.pair.l3_iou is None else _r6(self.pair.l3_iou),
            "status": self.status,
            "changed": bool(self.changed),
            "renamed": bool(self.renamed),
            "moved": bool(self.moved),
            "exceeded_metrics": list(self.exceeded_metrics),
            "gate_reasons": list(self.gate_reasons),
            "metrics": {name: m.to_dict() for name, m in self.metrics.items()},
            "topology": {
                "base": dict(self.topology_base),
                "head": dict(self.topology_head),
                "changed": bool(self.topology_changed),
            },
            "placement": self.placement,
            "surface": self.surface.to_dict(),
        }


def _added_item(inst: PartInstance, policy: Policy, kind: str) -> dict:
    proto = inst.proto
    allowed = policy.is_allowed(kind, inst.path, inst.name, *inst.path_parts)
    gated = bool((policy.gate.added if kind == "added" else policy.gate.removed) and not allowed)
    item = {
        "path": inst.path,
        "name": inst.name,
        "prototype": proto.proto_id if proto else "",
        "allowed": bool(allowed),
        "gated": gated,
        "world_centroid": [_r6(v) for v in inst.world_centroid],
    }
    if proto is not None:
        item["metrics"] = _rigid_summary(proto.metrics)
        item["topology"] = dict(proto.metrics.topology)
    return item


@dataclass
class DiffResult:
    """Everything the reporters need for one base/head comparison."""

    report: dict
    base: Model
    head: Model
    alignment: AlignmentResult
    policy: Policy
    part_reports: list[PartReport] = field(default_factory=list)

    @property
    def failed(self) -> bool:
        return bool(self.report["summary"]["gate"]["failed"])

    @property
    def exit_code(self) -> int:
        return 2 if self.failed else 0

    def to_dict(self) -> dict:
        return self.report


def compare_models(base: Model, head: Model, policy: Policy) -> DiffResult:
    """Compare two models and return a full, JSON-serializable report."""
    t_start = time.perf_counter()
    base.resolve()
    head.resolve()

    align = align_models(base, head, policy)
    t_aligned = time.perf_counter()

    gate = policy.gate
    gate_reasons: list[str] = []
    part_reports: list[PartReport] = []
    # Instanced assemblies share prototypes: the L3 surface comparison depends
    # only on the (base prototype, head prototype) pair, so compute it once.
    surface_cache: dict[tuple[tuple[int, ...], tuple[int, ...]], SurfaceDiff] = {}
    chirality_cache: dict[int, float | None] = {}

    def chirality_of(proto) -> float | None:
        cache_key = id(proto)
        if cache_key not in chirality_cache:
            chirality_cache[cache_key] = _vertex_chirality_signature(proto)
        return chirality_cache[cache_key]

    for pair in align.pairs:
        b, h = pair.base, pair.head
        bm = b.proto.metrics if b.proto is not None else None
        hm = h.proto.metrics if h.proto is not None else None
        if bm is None or hm is None:  # pragma: no cover - guarded by ingest
            raise PolicyError(f"matched pair {b.path!r}/{h.path!r} has no prototype metrics")

        violations: list[str] = []
        metrics: dict[str, MetricDelta] = {}

        vol_tol = policy.tolerances["volume"].allowed(bm.volume)
        metrics["volume"] = _scalar_metric(
            "volume", bm.volume, hm.volume, vol_tol, gate.volume, _METRIC_UNITS["volume"]
        )
        area_tol = policy.tolerances["surface_area"].allowed(bm.surface_area)
        metrics["surface_area"] = _scalar_metric(
            "surface_area", bm.surface_area, hm.surface_area, area_tol, gate.surface_area, _METRIC_UNITS["surface_area"]
        )
        metrics["obb_dims"] = _vector_metric(
            "obb_dims",
            bm.sorted_obb_dims,
            hm.sorted_obb_dims,
            policy.tolerances["obb"].abs,
            policy.tolerances["obb"].rel,
            False,
            _METRIC_UNITS["obb_dims"],
        )
        metrics["principal_moments"] = _vector_metric(
            "principal_moments",
            np.sort(bm.principal_moments),
            np.sort(hm.principal_moments),
            policy.tolerances["principal_moments"].abs,
            policy.tolerances["principal_moments"].rel,
            False,
            _METRIC_UNITS["principal_moments"],
        )

        for name, metric in metrics.items():
            if metric.gated and metric.exceeded:
                violations.append(_metric_reason(metric, h.name, h.path))

        # ---- topology -----------------------------------------------------
        topo_b = dict(bm.topology)
        topo_h = dict(hm.topology)
        topo_changed = topo_b != topo_h
        if gate.topology and topo_changed:
            parts_txt = ", ".join(
                f"{k} {topo_b.get(k, 0)}→{topo_h.get(k, 0)}"
                for k in sorted(set(topo_b) | set(topo_h))
                if topo_b.get(k, 0) != topo_h.get(k, 0)
            )
            violations.append(f"topology change on {h.name} ({h.path}): {parts_txt}")

        # ---- placement ----------------------------------------------------
        placement = _placement_delta(pair, policy)
        if gate.placement and placement["moved"]:
            violations.append(
                f"placement change on {h.name} ({h.path}): moved {placement['translation_mm']:.4f} mm, "
                f"rotated {placement['rotation_deg']:.4f}° (tolerance {placement['translation_tolerance_mm']:.4f} mm / "
                f"{placement['rotation_tolerance_deg']:.4f}°)"
            )

        renamed = _rename_identity(b) != _rename_identity(h)
        if gate.renamed and renamed:
            violations.append(f"renamed: {b.path} → {h.path}")

        # ---- L3 surface ---------------------------------------------------
        tolerance_mm = policy.surface.allowed(max(bm.char_size, hm.char_size))
        rigid_equal = _rigid_invariants_equal(bm, hm, topo_b, topo_h)
        if rigid_equal:
            # Metrics and topology are reflection-invariant: confirm that the
            # parts are not mirror images before trusting the fast path.
            sig_base = chirality_of(pair.base.proto)
            sig_head = chirality_of(pair.head.proto)
            if sig_base is None or sig_head is None:
                rigid_equal = False
            else:
                sig_scale = max(abs(sig_base), abs(sig_head))
                if abs(sig_base - sig_head) > 1e-8 + 1e-6 * sig_scale:
                    rigid_equal = False
        if rigid_equal:
            sdiff = SurfaceDiff(
                computed=False,
                identical=True,
                skipped_reason=(
                    "rigid-invariant metrics and topology are numerically identical; "
                    "surface check skipped by the identical fast path"
                ),
                tolerance_mm=tolerance_mm,
                exceeded=False,
            )
        else:
            cache_key = (pair.base.proto.key, pair.head.proto.key)
            cached = surface_cache.get(cache_key)
            if cached is not None:
                sdiff = cached
            else:
                try:
                    sdiff = compare_surfaces(pair.base.proto, pair.head.proto, policy)
                except StepDiffError as exc:
                    sdiff = SurfaceDiff(
                        computed=False,
                        identical=False,
                        skipped_reason=f"surface comparison failed: {exc}",
                        tolerance_mm=tolerance_mm,
                        exceeded=False,
                    )
                surface_cache[cache_key] = sdiff
        if gate.hausdorff:
            if sdiff.computed and sdiff.exceeded:
                violations.append(
                    f"surface distance on {h.name} ({h.path}): Hausdorff {sdiff.hausdorff_mm:.4f} mm > "
                    f"tolerance {sdiff.tolerance_mm:.4f} mm "
                    f"(base→head {sdiff.hausdorff_base_to_head_mm:.4f}, head→base {sdiff.hausdorff_head_to_base_mm:.4f})"
                )
            elif not sdiff.computed and not sdiff.identical:
                # Fail closed: an unavailable geometric check must not silently
                # pass the gate.
                violations.append(
                    f"surface check on {h.name} ({h.path}) could not be completed: "
                    f"{sdiff.skipped_reason or 'comparison not computed'}"
                )

        exceeded_metrics = [name for name, m in metrics.items() if m.exceeded]
        if topo_changed:
            exceeded_metrics.append("topology")
        if sdiff.computed and sdiff.exceeded:
            exceeded_metrics.append("hausdorff")

        changed = bool(
            any(m.exceeded for m in metrics.values())
            or topo_changed
            or (sdiff.computed and sdiff.exceeded)
        )
        moved = bool(placement["moved"])
        if changed:
            status = "changed"
        elif moved:
            status = "moved"
        elif renamed:
            status = "renamed"
        else:
            status = "unchanged"

        gate_reasons.extend(violations)
        part_reports.append(
            PartReport(
                pair=pair,
                metrics=metrics,
                topology_base=topo_b,
                topology_head=topo_h,
                topology_changed=topo_changed,
                placement=placement,
                surface=sdiff,
                renamed=renamed,
                moved=moved,
                changed=changed,
                status=status,
                exceeded_metrics=exceeded_metrics,
                gate_reasons=violations,
            )
        )

    # ---- added / removed --------------------------------------------------
    added_items: list[dict] = []
    for inst in align.added:
        item = _added_item(inst, policy, "added")
        added_items.append(item)
        if item["gated"]:
            gate_reasons.append(
                f"part added: {inst.path} (not permitted by [gate].allow_added)"
            )
    removed_items: list[dict] = []
    for inst in align.removed:
        item = _added_item(inst, policy, "removed")
        removed_items.append(item)
        if item["gated"]:
            gate_reasons.append(
                f"part removed: {inst.path} (not permitted by [gate].allow_removed)"
            )

    t_end = time.perf_counter()

    matched = len(part_reports)
    counts = {
        "base_instances": len(base.instances),
        "head_instances": len(head.instances),
        "ignored_base": len(align.ignored_base),
        "ignored_head": len(align.ignored_head),
        "matched": matched,
        "l1_matches": sum(1 for p in part_reports if p.pair.method == "L1"),
        "l2_matches": sum(1 for p in part_reports if p.pair.method == "L2"),
        "l3_matches": sum(1 for p in part_reports if p.pair.method == "L3"),
        "unchanged": sum(1 for p in part_reports if p.status == "unchanged"),
        "changed": sum(1 for p in part_reports if p.status == "changed"),
        "moved": sum(1 for p in part_reports if p.moved),
        "renamed": sum(1 for p in part_reports if p.renamed),
        "added": len(added_items),
        "removed": len(removed_items),
    }
    has_changes = bool(
        counts["changed"] or counts["moved"] or counts["renamed"] or counts["added"] or counts["removed"]
    )
    failed = bool(gate_reasons)

    report: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "tool": {
            "name": TOOL_NAME,
            "version": TOOL_VERSION,
            "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        },
        "base": asdict(base.source),
        "head": asdict(head.source),
        "policy": policy.to_dict(),
        "summary": {
            "status": "fail" if failed else "pass",
            "has_changes": has_changes,
            "counts": counts,
            "alignment_passes": align.passes,
            "ignored": {
                "base": [i.path for i in align.ignored_base],
                "head": [i.path for i in align.ignored_head],
            },
            "gate": {
                "failed": failed,
                "failed_count": len(gate_reasons),
                "reasons": gate_reasons,
                "toggles": {
                    "volume": bool(gate.volume),
                    "surface_area": bool(gate.surface_area),
                    "topology": bool(gate.topology),
                    "hausdorff": bool(gate.hausdorff),
                    "added": bool(gate.added),
                    "removed": bool(gate.removed),
                    "placement": bool(gate.placement),
                    "renamed": bool(gate.renamed),
                },
                "allow_added": list(gate.allow_added),
                "allow_removed": list(gate.allow_removed),
                "ignore_patterns": list(policy.ignore_patterns),
            },
            "timing_ms": {
                "alignment": _r6((t_aligned - t_start) * 1000.0, 3),
                "parts": _r6((t_end - t_aligned) * 1000.0, 3),
                "total": _r6((t_end - t_start) * 1000.0, 3),
            },
        },
        "added": added_items,
        "removed": removed_items,
        "parts": [p.to_dict() for p in part_reports],
    }

    return DiffResult(
        report=report,
        base=base,
        head=head,
        alignment=align,
        policy=policy,
        part_reports=part_reports,
    )
