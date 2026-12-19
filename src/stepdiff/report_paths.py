"""Preflight report destinations before either CLI can overwrite an input."""

from __future__ import annotations

from pathlib import Path


def _same_file(left: Path, right: Path) -> bool:
    # resolve also compares two not-yet-created outputs beneath symlinked dirs.
    if left.resolve() == right.resolve():
        return True
    try:
        return left.samefile(right)  # different names for one existing hard link
    except FileNotFoundError:
        return False


def check_report_paths(
    inputs: dict[str, Path | None],
    json_out: Path | None,
    md_out: Path | None,
    html_out: Path | None,
) -> None:
    """Raise on overlapping input/output or output/output; inputs may coincide."""
    protected = {label: path for label, path in inputs.items() if path is not None}
    for label, path in (("--json", json_out), ("--md", md_out), ("--html", html_out)):
        if path is None:
            continue
        for other_label, other in protected.items():
            if _same_file(path, other):
                raise ValueError(f"{label} and {other_label} point to the same file: {path}")
        protected[label] = path
