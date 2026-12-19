"""Shared destination checks and staged publication for CLI report sets."""

from __future__ import annotations

import os
import stat
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Callable


def _same_file(left: Path, right: Path) -> bool:
    if left == right:
        return True
    try:
        return left.samefile(right)  # different names for one existing hard link
    except FileNotFoundError:
        return False


def _destination_mode(label: str, path: Path) -> int | None:
    """Refuse directory, special-file, and blocked-parent paths without writing."""
    try:
        mode = path.stat().st_mode
    except FileNotFoundError:
        mode = None
    except OSError as exc:
        raise OSError(f"{label}: {path}: {exc}") from exc
    if mode is not None and not stat.S_ISREG(mode):
        raise ValueError(f"{label}: destination is not a regular file: {path}")
    for parent in path.parents:
        try:
            parent_mode = parent.stat().st_mode
        except FileNotFoundError:
            continue
        except OSError as exc:
            raise OSError(f"{label}: {parent}: {exc}") from exc
        if not stat.S_ISDIR(parent_mode):
            raise ValueError(f"{label}: parent is not a directory: {parent}")
        break
    return mode


def check_report_paths(
    inputs: dict[str, Path | None],
    json_out: Path | None,
    md_out: Path | None,
    html_out: Path | None,
) -> None:
    """Raise on invalid or overlapping destinations without changing any files."""
    protected = {label: path.resolve() for label, path in inputs.items() if path is not None}
    for label, path in (("--json", json_out), ("--md", md_out), ("--html", html_out)):
        if path is None:
            continue
        resolved = path.resolve()
        _destination_mode(label, resolved)
        for other_label, other in protected.items():
            if _same_file(resolved, other):
                raise ValueError(f"{label} and {other_label} point to the same file: {path}")
            if resolved in other.parents or other in resolved.parents:
                raise ValueError(f"{label} and {other_label} cannot be both a file and its parent: {path}")
        protected[label] = resolved


def publish_reports(outputs: list[tuple[str, Path, Callable[[], str]]]) -> None:
    """Stage all content beside each destination before replacing any report.

    Each replacement is atomic on a supported same-volume filesystem. The set
    is not atomic: if a later rename fails, report what already changed.
    """
    staged: list[tuple[Path, Path]] = []
    published: list[Path] = []
    try:
        for label, path, render in outputs:
            # Follow symlink destinations as the individual report writers do.
            target = path.resolve()
            mode = _destination_mode(label, target)
            try:
                target.parent.mkdir(parents=True, exist_ok=True)
                if mode is not None:
                    # Check write access without truncating the existing report.
                    os.close(os.open(target, os.O_WRONLY))
                with NamedTemporaryFile(
                    mode="w", encoding="utf-8", dir=target.parent,
                    prefix=".stepdiff-", suffix=".tmp", delete=False,
                ) as temp:
                    staged.append((Path(temp.name), target))
                    temp.write(render())
                if mode is not None:
                    os.chmod(staged[-1][0], stat.S_IMODE(mode))
            except OSError as exc:
                raise OSError(f"{label}: {target}: {exc}") from exc
        for temp_path, target in staged:
            try:
                temp_path.replace(target)
            except OSError as exc:
                already = ", ".join(str(path) for path in published) or "none"
                raise OSError(f"unable to publish {target}: {exc}; already published: {already}") from exc
            published.append(target)
    finally:
        for temp_path, _ in staged:
            try:
                temp_path.unlink(missing_ok=True)
            except OSError:
                # Cleanup must not mask the original failure.
                pass
