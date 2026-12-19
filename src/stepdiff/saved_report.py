"""Read a saved STEP-Diff report without importing the geometry engine."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import SCHEMA_VERSION, TOOL_NAME


def load_saved_report(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise ValueError(f"not a report file: {str(path)!r}")
    report = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(report, dict) or report.get("schema_version") != SCHEMA_VERSION:
        raise ValueError(f"expected STEP-Diff report schema {SCHEMA_VERSION}")
    tool = report.get("tool")
    if not isinstance(tool, dict) or tool.get("name") != TOOL_NAME:
        raise ValueError("expected a STEP-Diff report")
    return report


@dataclass(frozen=True)
class InputCheck:
    side: str
    path: Path
    expected: str
    actual: str
    matches_other_side: str | None


def _recorded_sha(report: dict[str, Any], side: str) -> str | None:
    source = report.get(side)
    value = source.get("sha256") if isinstance(source, dict) else None
    if isinstance(value, str) and re.fullmatch(r"[0-9a-fA-F]{64}", value):
        return value.lower()
    return None


def check_inputs(report_path: Path, base: Path | None, head: Path | None) -> list[InputCheck]:
    if base is None and head is None:
        raise ValueError("specify --base and/or --head")
    report = load_saved_report(report_path)
    checks: list[InputCheck] = []
    for side, path, other in (("base", base, "head"), ("head", head, "base")):
        if path is None:
            continue
        expected = _recorded_sha(report, side)
        if expected is None:
            raise ValueError(f"{side}.sha256: no valid raw file SHA-256 in this report")
        if not path.is_file():
            raise ValueError(f"{side}: not a regular file: {str(path)!r}")
        # Read the explicit candidate, never report[side]["path"] (possibly stale
        # or from another machine). file_digest streams; no STEP/OCP load.
        with path.open("rb") as stream:
            actual = hashlib.file_digest(stream, "sha256").hexdigest()
        crossed = other if expected != actual and actual == _recorded_sha(report, other) else None
        checks.append(InputCheck(side, path, expected, actual, crossed))
    return checks
