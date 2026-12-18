"""OpenCascade XCAF based STEP assembly ingestion.

Reads product structure + names + instance locations with
``STEPCAFControl_Reader``, walks the XCAF assembly tree ourselves (so that we
get exact local placement transforms and prototype sharing), and computes
rigid-invariant metrics for every unique prototype shape.

The walker never relies on OpenCascade for the assembly footprint: it
accumulates ``world = parent_world @ component_location``.  Prototype shapes
are fetched with ``ShapeTool.GetShape_s(prototype_label)`` in their local
frame; instance geometry is therefore ``world @ prototype_local_geometry``.
"""

from __future__ import annotations

import re
from pathlib import Path

import numpy as np
from OCP.IFSelect import IFSelect_RetDone
from OCP.STEPCAFControl import STEPCAFControl_Reader
from OCP.STEPControl import STEPControl_AsIs
from OCP.TCollection import TCollection_ExtendedString
from OCP.TDataStd import TDataStd_Name
from OCP.TDF import TDF_Label
from OCP.TDocStd import TDocStd_Document
from OCP.TopLoc import TopLoc_Location
from OCP.XCAFDoc import XCAFDoc_DocumentTool
from OCP.collections import Sequence_TDF_Label
from OCP.STEPControl import STEPControl_Reader

from ..models import IngestError, Model, PartInstance, Prototype, SourceInfo
from .metrics import compute_shape_metrics
from .ocp_log import quiet_ocp_success
from .part21 import analyze_part21

_AUTO_NAME_RE = re.compile(r"^=>\s*\[.*\]\s*$")


def _label_key(label: TDF_Label) -> tuple[int, ...]:
    """Stable prototype identifier: tag path from the document root."""
    tags: list[int] = []
    cursor = label
    while not cursor.IsRoot():
        tags.append(int(cursor.Tag()))
        cursor = cursor.Father()
    return tuple(reversed(tags))


def _clean_name(raw: str | None) -> str | None:
    if raw is None:
        return None
    name = re.sub(r"\s+", " ", raw).strip()
    if not name or _AUTO_NAME_RE.match(name) or name.startswith("=>"):
        return None
    return name


def _raw_name(label: TDF_Label) -> str | None:
    attr = TDataStd_Name()
    try:
        if label.FindAttribute(TDataStd_Name.GetID_s(), attr):
            return str(attr.Get().ToExtString())
    except Exception:  # pragma: no cover - defensive against malformed attributes
        return None
    return None


def _loc_matrix(loc: TopLoc_Location) -> np.ndarray:
    trsf = loc.Transformation()
    mat = np.eye(4)
    for r in range(3):
        for c in range(4):
            mat[r, c] = trsf.Value(r + 1, c + 1)
    return mat


def _read_xcaf(path: Path) -> tuple[TDocStd_Document, object]:
    doc = TDocStd_Document(TCollection_ExtendedString("MDTV-XCAF"))
    reader = STEPCAFControl_Reader()
    reader.SetNameMode(True)
    reader.SetColorMode(False)
    reader.SetLayerMode(False)
    reader.SetPropsMode(False)
    # OCP prints read/transfer statistics straight to fd 1; keep real errors.
    with quiet_ocp_success():
        status = reader.ReadFile(str(path))
        if status != IFSelect_RetDone:
            raise IngestError(
                f"OpenCascade could not read STEP file {str(path)!r} (status {status}); "
                "it may be malformed, truncated, or not a Part 21 exchange file"
            )
        if not reader.Transfer(doc):
            raise IngestError(f"OpenCascade failed to transfer STEP file {str(path)!r} into XCAF")
    shape_tool = XCAFDoc_DocumentTool.ShapeTool_s(doc.Main())
    return doc, shape_tool


def ingest_step(path: str | Path) -> Model:
    """Parse a STEP file into a :class:`Model` (assembly instances + prototypes)."""
    path = Path(path)
    if not path.is_file():
        raise IngestError(f"STEP file not found: {str(path)!r}")
    if path.stat().st_size == 0:
        raise IngestError(f"STEP file is empty: {str(path)!r}")

    p21 = analyze_part21(path)
    warnings = list(p21.warnings)

    try:
        _doc, st = _read_xcaf(path)
    except IngestError:
        raise
    except Exception as exc:  # pragma: no cover - OCC error translation
        raise IngestError(f"OpenCascade failed to read STEP file {str(path)!r}: {exc}") from exc

    prototypes: dict[tuple[int, ...], Prototype] = {}
    instances: list[PartInstance] = []
    free = Sequence_TDF_Label()
    try:
        st.GetFreeShapes(free)
    except Exception as exc:  # pragma: no cover
        raise IngestError(f"failed to enumerate top-level shapes in {str(path)!r}: {exc}") from exc

    root_names: list[str] = []
    root_counter = 0

    def get_prototype(proto_label: TDF_Label, name_hint: str | None) -> Prototype:
        key = _label_key(proto_label)
        proto = prototypes.get(key)
        if proto is not None:
            return proto
        shape = st.GetShape_s(proto_label)
        if shape.IsNull():
            raise IngestError(f"empty shape encountered for prototype at {key!r}")
        name = _clean_name(_raw_name(proto_label)) or name_hint or f"Part_{len(prototypes) + 1}"
        try:
            metrics = compute_shape_metrics(shape)
        except IngestError:
            raise
        except Exception as exc:  # pragma: no cover - OCC error translation
            raise IngestError(f"failed to measure prototype {name!r}: {exc}") from exc
        proto = Prototype(key=key, name=name, metrics=metrics, shape=shape)
        prototypes[key] = proto
        return proto

    def add_leaf(proto_label: TDF_Label, prefix: tuple[str, ...], world: np.ndarray, hint: str | None) -> None:
        leaf_name = _clean_name(_raw_name(proto_label)) or hint or f"Part_{len(instances) + 1}"
        proto = get_prototype(proto_label, leaf_name)
        path_parts = prefix + (leaf_name,)
        instances.append(
            PartInstance(
                path="/".join(path_parts),
                name=leaf_name,
                path_parts=path_parts,
                prototype_key=proto.key,
                world=np.array(world, dtype=float, copy=True),
                proto=proto,
            )
        )

    def visit_component(comp: TDF_Label, prefix: tuple[str, ...], parent_cum: np.ndarray) -> None:
        ref = TDF_Label()
        is_ref = False
        try:
            is_ref = st.IsReference_s(comp) and st.GetReferredShape_s(comp, ref) and not ref.IsNull()
        except Exception:  # pragma: no cover - defensive
            is_ref = False
        hint = _clean_name(_raw_name(comp))
        if is_ref:
            world_c = parent_cum @ _loc_matrix(st.GetLocation_s(comp))
            visit_target(ref, world_c, prefix, hint, is_component=True)
        else:
            visit_target(comp, parent_cum, prefix, hint, is_component=True)

    def visit_target(
        target: TDF_Label,
        cum: np.ndarray,
        prefix: tuple[str, ...],
        hint: str | None,
        is_component: bool = False,
    ) -> None:
        try:
            is_assembly = bool(st.IsAssembly_s(target))
        except Exception as exc:  # pragma: no cover
            raise IngestError(f"failed to classify XCAF label: {exc}") from exc
        if is_assembly:
            asm_name = _clean_name(_raw_name(target)) or hint or "Assembly"
            child_cum = cum @ _loc_matrix(st.GetLocation_s(target))
            comps = Sequence_TDF_Label()
            try:
                has_components = st.GetComponents_s(target, comps)
            except Exception as exc:  # pragma: no cover
                raise IngestError(f"failed to enumerate assembly components: {exc}") from exc
            if not has_components or comps.Length() == 0:
                warnings.append(f"assembly {('/'.join(prefix + (asm_name,)))!r} contains no components")
                return
            for idx in range(1, comps.Length() + 1):
                visit_component(comps.Value(idx), prefix + (asm_name,), child_cum)
            return
        # Leaf (shape or simple shape, possibly a free shape without assembly).
        leaf_hint = hint if is_component else None
        add_leaf(target, prefix, cum, leaf_hint)

    for idx in range(1, free.Length() + 1):
        root_counter += 1
        root = free.Value(idx)
        root_hint = _clean_name(_raw_name(root)) or f"Root_{root_counter}"
        root_names.append(root_hint)
        ref = TDF_Label()
        if st.IsReference_s(root):
            try:
                st.GetReferredShape_s(root, ref)
            except Exception:  # pragma: no cover
                ref = TDF_Label()
        if not ref.IsNull() and st.IsReference_s(root):
            visit_target(ref, _loc_matrix(st.GetLocation_s(root)), (), root_hint, is_component=False)
        else:
            visit_target(root, np.eye(4), (), root_hint if st.IsAssembly_s(root) else None, is_component=False)

    if not instances:
        raise IngestError(f"no part instances found in STEP file {str(path)!r} (no usable shape products)")

    # Make paths unique when identical-named siblings exist; order stacked
    # duplicates deterministically by world centroid so the suffix mapping is
    # stable across re-exports.
    by_path: dict[str, list[int]] = {}
    for i, inst in enumerate(instances):
        by_path.setdefault(inst.path, []).append(i)
    for part_path, idxs in by_path.items():
        if len(idxs) <= 1:
            continue
        def sort_key(i: int) -> tuple:
            proto = prototypes[instances[i].prototype_key]
            c = instances[i].world[:3, :3] @ proto.metrics.centroid + instances[i].world[:3, 3]
            return (round(float(c[0]), 2), round(float(c[1]), 2), round(float(c[2]), 2), i)

        ordered = sorted(idxs, key=sort_key)
        for rank, i in enumerate(ordered):
            inst = instances[i]
            suffix = f"#{rank + 1}"
            inst.path = inst.path + suffix
            inst.path_parts = inst.path_parts[:-1] + (inst.path_parts[-1] + suffix,)

    source = SourceInfo(
        path=str(path),
        size_bytes=p21.size_bytes,
        sha256=p21.sha256,
        canonical_hash=p21.canonical_hash,
        schema=p21.schema,
        header=p21.header,
        length_unit=p21.length_unit,
        length_unit_scale_mm=p21.length_unit_scale_mm,
        root_names=root_names,
        entity_count=p21.entity_count,
        warnings=warnings,
    )
    model = Model(source=source, prototypes=prototypes, instances=instances)
    model.resolve()
    return model
