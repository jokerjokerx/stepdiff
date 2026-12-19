"""Export occurrence-level review rows from an existing schema 1.0 report."""

from __future__ import annotations

import csv
import io
import json
import re
from pathlib import Path
from typing import TypeVar

from . import SCHEMA_VERSION, TOOL_NAME

_T = TypeVar("_T")
_FORMULA_PREFIX = re.compile(r"^[\s\ufeff]*[=+\-@＝＋－＠]")
_COLUMNS = ("change_types", "base_name", "head_name", "base_path", "head_path",
            "gate_failed", "exceeded_metrics", "gate_reason")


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


def _change_rows(report):
    if not isinstance(report, dict) or report.get("schema_version") != SCHEMA_VERSION:
        raise ValueError(f"expected STEP-Diff report schema {SCHEMA_VERSION}")
    if _field(report, "tool", dict, "report").get("name") != TOOL_NAME:
        raise ValueError("expected a STEP-Diff report")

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
                yield ("|".join(flags) or "gate_only", _field(item, "base_name", str, at),
                       _field(item, "name", str, at), _field(item, "base_path", str, at),
                       _field(item, "head_path", str, at), bool(reasons),
                       "|".join(_strings(item, "exceeded_metrics", at)), "\n".join(reasons))
            else:
                name = _field(item, "name", str, at)
                path = _field(item, "path", str, at)
                gated = _field(item, "gated", bool, at)
                removed = group == "removed"
                yield (group, name if removed else "", "" if removed else name,
                       path if removed else "", "" if removed else path, gated, "",
                       f"BOM: {group}" if gated else "")


def export_changes(report_path: Path, out_path: Path, only_gated: bool = False) -> int:
    report = json.loads(report_path.read_text(encoding="utf-8-sig"))
    # Validate all rows before creating output. The original JSON remains canonical.
    stream = io.StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow(_COLUMNS)
    count = 0
    for kind, base, head, base_path, head_path, failed, metrics, reason in _change_rows(report):
        if only_gated and not failed:
            continue
        writer.writerow(_sheet_text(v) for v in (
            kind, base, head, base_path, head_path, "true" if failed else "false", metrics, reason
        ))
        count += 1
    out_path.parent.mkdir(parents=True, exist_ok=True)
    # Exclusive creation also protects aliases to the source or an existing report.
    with out_path.open("x", encoding="utf-8-sig", newline="") as target:
        target.write(stream.getvalue())
    return count
