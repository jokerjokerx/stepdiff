"""Report serialisation: JSON, GitHub PR Markdown and offline Three.js HTML."""

from __future__ import annotations

from functools import partial
from pathlib import Path

from ..diff.engine import DiffResult
from ..report_paths import publish_reports
from .html_report import build_viewer_data, render_html, write_html_report
from .json_report import render_json, write_json_report
from .markdown import MARKER, render_markdown, write_markdown_report

__all__ = [
    "MARKER",
    "build_viewer_data",
    "render_html",
    "render_json",
    "render_markdown",
    "write_html_report",
    "write_json_report",
    "write_markdown_report",
]


def write_report_set(
    result: DiffResult,
    json_out: Path | None,
    md_out: Path | None,
    html_out: Path | None,
) -> list[tuple[str, Path]]:
    """Publish all requested CLI reports, staging content before replacement."""
    outputs = [
        (label, path, partial(render, result))
        for label, path, render in (
            ("JSON", json_out, render_json),
            ("Markdown", md_out, render_markdown),
            ("HTML", html_out, render_html),
        )
        if path is not None
    ]
    publish_reports(outputs)
    return [(label, path) for label, path, _ in outputs]
