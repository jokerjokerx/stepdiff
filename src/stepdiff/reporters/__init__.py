"""Report serialisation: JSON, GitHub PR Markdown and offline Three.js HTML."""

from __future__ import annotations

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
