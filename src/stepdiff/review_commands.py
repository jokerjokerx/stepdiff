"""Shared command behaviour for both installed and source-only report review."""

from __future__ import annotations

import sys
from pathlib import Path

from .change_csv import export_changes
from .saved_report import check_inputs

EXIT_INPUT_MISMATCH = 1


def _error(message: str) -> int:
    print(f"错误：{message}", file=sys.stderr)
    return 3


def run_verify_inputs(report: Path, base: Path | None, head: Path | None) -> int:
    try:
        checks = check_inputs(report, base, head)
    except (OSError, ValueError) as exc:
        return _error(str(exc))
    for check in checks:
        match = check.actual == check.expected
        print(f"{check.side}: {'MATCH' if match else 'MISMATCH'}  {str(check.path)!r}")
        if not match:
            print(f"  expected SHA-256: {check.expected}")
            print(f"  actual   SHA-256: {check.actual}")
            if check.matches_other_side:
                print(f"  matches report.{check.matches_other_side} instead")
    if base is None or head is None:
        print(f"{'base' if base is None else 'head'}: NOT CHECKED")
    return EXIT_INPUT_MISMATCH if any(c.actual != c.expected for c in checks) else 0


def run_export_csv(
    report: Path, out: Path, only_gated: bool, *, surface_evidence: bool = False
) -> int:
    try:
        count = export_changes(report, out, only_gated, surface_evidence=surface_evidence)
    except FileExistsError:
        return _error(f"目标已存在：{out}；请指定新文件。")
    except (OSError, ValueError) as exc:
        return _error(f"无法导出变更清单：{exc}")
    print(f"已导出 {count} 行：{out}")
    return 0
