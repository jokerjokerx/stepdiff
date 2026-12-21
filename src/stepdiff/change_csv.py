"""Export occurrence-level review rows from an existing schema 1.0 report."""

from __future__ import annotations

import csv
import io
import math
import re
from pathlib import Path
from typing import TypeVar

from .saved_report import load_saved_report

_T = TypeVar("_T")
_FORMULA_PREFIX = re.compile(r"^[\s\ufeff]*[=+\-@＝＋－＠]")
_COLUMNS = ("change_types", "base_name", "head_name", "base_path", "head_path",
            "gate_failed", "exceeded_metrics", "gate_reason")
_SURFACE_COLUMNS = ("topology_changed", "surface_status", "hausdorff_mm", "surface_tolerance_mm")


def _field(obj: object, key: str, kind: type[_T], where: str) -> _T:
    value = obj.get(key) if isinstance(obj, dict) else None
    if not isinstance(value, kind):
        raise ValueError(f"{where}.{key}: expected {kind.__name__}")
    return value


def _strings(obj: object, key: str, where: str) -> list[str]:
    values = _field(obj, key, list, where)
    if not all(isinstance(v, str) for v in values):
        raise ValueError(f"{where}.{key}: expected a list of strings")
    return values


def _sheet_text(value: str) -> str:
    # Quoting CSV fields alone does not stop Excel evaluating a formula.
    if value.startswith(("\t", "\r", "\n")) or _FORMULA_PREFIX.match(value):
        return "'" + value
    return value


def _distance_cell(surface: dict, key: str, at: str) -> str:
    value = surface.get(key)
    if type(value) in (int, float):
        try:
            if math.isfinite(value) and value >= 0:
                return str(0.0 if value == 0 else value)
        except OverflowError:
            pass  # JSON integers can be too large to be a finite measurement.
    raise ValueError(f"{at}.{key}: expected a finite non-negative number")


def _surface_fields(item: dict, at: str) -> tuple[str, str, str, str]:
    topology_changed = ""
    if "topology" in item:
        topology = _field(item, "topology", dict, at)
        topology_changed = "true" if _field(topology, "changed", bool, f"{at}.topology") else "false"
    if "surface" not in item:
        return topology_changed, "not_recorded", "", ""
    surface = _field(item, "surface", dict, at)
    location = f"{at}.surface"
    if not _field(surface, "computed", bool, location):
        state = "fast_path" if _field(surface, "identical", bool, location) else "not_computed"
        return topology_changed, state, "", ""  # Ignore placeholder zero values.
    # The saved verdict can use greater precision than the rounded saved mm.
    # It describes the measured threshold, not whether the policy enabled a gate.
    state = "over_tolerance" if _field(surface, "exceeded", bool, location) else "within_tolerance"
    return topology_changed, state, _distance_cell(surface, "hausdorff_mm", location), _distance_cell(
        surface, "tolerance_mm", location
    )


def _change_rows(report, surface_evidence: bool):
    for group in ("parts", "added", "removed"):
        for i, item in enumerate(_field(report, group, list, "report")):
            at = f"{group}[{i}]"
            if group == "parts":
                flags = [f for f in ("changed", "moved", "renamed") if _field(item, f, bool, at)]
                reasons = _strings(item, "gate_reasons", at)
                if not flags and not reasons:
                    continue
                # A failed/unavailable measurement can block a gate without
                # confirming a geometric change. Never drop or mislabel it.
                row = ("|".join(flags) or "gate_only", _field(item, "base_name", str, at),
                       _field(item, "name", str, at), _field(item, "base_path", str, at),
                       _field(item, "head_path", str, at), bool(reasons),
                       "|".join(_strings(item, "exceeded_metrics", at)), "\n".join(reasons))
                yield (*row, *_surface_fields(item, at)) if surface_evidence else row
            else:
                name = _field(item, "name", str, at)
                path = _field(item, "path", str, at)
                gated = _field(item, "gated", bool, at)
                removed = group == "removed"
                row = (group, name if removed else "", "" if removed else name,
                       path if removed else "", "" if removed else path, gated, "",
                       f"BOM: {group}" if gated else "")
                yield (*row, "", "not_applicable", "", "") if surface_evidence else row


def export_changes(
    report_path: Path, out_path: Path, only_gated: bool = False, *, surface_evidence: bool = False
) -> int:
    report = load_saved_report(report_path)
    # Validate all rows before creating output. The original JSON remains canonical.
    stream = io.StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow(_COLUMNS + (_SURFACE_COLUMNS if surface_evidence else ()))
    count = 0
    for kind, base, head, base_path, head_path, failed, metrics, reason, *evidence in _change_rows(
        report, surface_evidence
    ):
        if only_gated and not failed:
            continue
        writer.writerow(_sheet_text(v) for v in (
            kind, base, head, base_path, head_path, "true" if failed else "false", metrics, reason, *evidence
        ))
        count += 1
    out_path.parent.mkdir(parents=True, exist_ok=True)
    # Exclusive creation also protects aliases to the source or an existing report.
    with out_path.open("x", encoding="utf-8-sig", newline="") as target:
        target.write(stream.getvalue())
    return count
