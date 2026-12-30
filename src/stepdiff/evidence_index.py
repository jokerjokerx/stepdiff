"""ADR-04 Shared Evidence Index adapter for STEP-Diff (pure Python stdlib, no OCP import)."""

from __future__ import annotations

import hashlib
import re
from datetime import UTC, datetime
from pathlib import Path

from stepdiff import TOOL_VERSION

FORBIDDEN_UNIFIED_KEYS = frozenset(
    {
        "overall_pass",
        "overall_green",
        "combined_green",
        "unified_status",
        "unified_verdict",
        "machine_approved",
        "safety_certified",
    }
)
FORBIDDEN_RAW_SOURCE_KEYS = frozenset(
    {"raw_gcode", "raw_line", "step_content", "st_source"}
)

_SHA256_HEX_RE = re.compile(r"^[0-9a-f]{64}$")
_WIN_ABS_RE = re.compile(r"^[A-Za-z]:[\\/]")

REQUIRED_ENTRY_KEYS = (
    "tool_name",
    "tool_version",
    "declared_scope",
    "independent_status",
    "artifact_ref",
    "artifact_sha256",
    "recorded_at_utc",
)


def _scan_forbidden_keys(obj: object) -> None:
    if isinstance(obj, dict):
        for key, val in obj.items():
            if key in FORBIDDEN_UNIFIED_KEYS:
                raise ValueError(
                    f"Forbidden unified-verdict key in evidence entry: '{key}'."
                )
            if key in FORBIDDEN_RAW_SOURCE_KEYS:
                raise ValueError(
                    f"Forbidden raw-source key in evidence entry: '{key}'."
                )
            _scan_forbidden_keys(val)
    elif isinstance(obj, list):
        for item in obj:
            _scan_forbidden_keys(item)


def _validate_artifact_ref(ref: object) -> str:
    if not isinstance(ref, str) or not ref.strip():
        raise ValueError("artifact_ref must be a non-empty relative string.")
    if ref.startswith(("/", "\\\\", "//")) or _WIN_ABS_RE.match(ref):
        raise ValueError(f"artifact_ref must not be an absolute or UNC path: '{ref}'.")
    parts = re.split(r"[\\/]", ref)
    if ".." in parts:
        raise ValueError(f"artifact_ref must not contain '..' traversal: '{ref}'.")
    return ref


def validate_evidence_entry(entry: dict[str, object]) -> dict[str, str]:
    """Validate an ADR-04 evidence entry dict and fail closed on policy/path violations."""
    if not isinstance(entry, dict):
        raise ValueError("Evidence entry must be a JSON object.")  # noqa: TRY004
    _scan_forbidden_keys(entry)

    validated: dict[str, str] = {}
    for key in REQUIRED_ENTRY_KEYS:
        val = entry.get(key)
        if not isinstance(val, str) or not val.strip():
            raise ValueError(
                f"Evidence entry field '{key}' must be a non-empty string."
            )
        validated[key] = val

    if validated["tool_name"] != "stepdiff":
        raise ValueError(
            f"Expected tool_name='stepdiff', got '{validated['tool_name']}'."
        )
    validated["artifact_ref"] = _validate_artifact_ref(validated["artifact_ref"])
    if not _SHA256_HEX_RE.fullmatch(validated["artifact_sha256"]):
        raise ValueError("artifact_sha256 must be a 64-character lowercase hex digest.")
    return validated


def build_stepdiff_evidence_entry(
    report_path: Path,
    *,
    declared_scope: str,
    independent_status: str,
    artifact_ref: str | None = None,
    tool_version: str | None = None,
) -> dict[str, str]:
    """Compute real SHA-256 of `report_path` and return a validated ADR-04 entry dict."""
    raw = report_path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    ref = artifact_ref if artifact_ref is not None else report_path.name
    entry: dict[str, object] = {
        "tool_name": "stepdiff",
        "tool_version": tool_version or TOOL_VERSION,
        "declared_scope": declared_scope,
        "independent_status": independent_status,
        "artifact_ref": ref,
        "artifact_sha256": digest,
        "recorded_at_utc": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    return validate_evidence_entry(entry)
