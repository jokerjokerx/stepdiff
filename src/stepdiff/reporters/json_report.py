"""JSON report serialisation (machine-readable contract)."""

from __future__ import annotations

import json
from pathlib import Path

from ..diff.engine import DiffResult


def render_json(result: DiffResult) -> str:
    """Serialise the report as pretty-printed UTF-8 JSON with a trailing newline."""
    return json.dumps(result.report, ensure_ascii=False, indent=2) + "\n"


def write_json_report(result: DiffResult, path: str | Path) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(render_json(result), encoding="utf-8")
    return target
