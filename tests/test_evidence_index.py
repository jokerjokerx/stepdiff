"""Unit tests for STEP-Diff ADR-04 Shared Evidence Index adapter."""

from __future__ import annotations

import hashlib
import os
import subprocess
import sys
from pathlib import Path

import pytest

from stepdiff.evidence_index import (
    build_stepdiff_evidence_entry,
    validate_evidence_entry,
)


def test_no_ocp_imported_by_evidence_index() -> None:
    env = os.environ.copy()
    src_dir = str(Path(__file__).resolve().parent.parent / "src")
    env["PYTHONPATH"] = src_dir + (
        os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else ""
    )
    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import sys, stepdiff.evidence_index; "
                "assert not any(n == 'OCP' or n.startswith('OCP.') for n in sys.modules)"
            ),
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr


def test_build_stepdiff_evidence_entry_real_sha256(tmp_path: Path) -> None:
    report = tmp_path / "stepdiff_report.json"
    payload = b'{"summary": {"added": 0, "removed": 0, "modified": 0}}\n'
    report.write_bytes(payload)
    expected_sha = hashlib.sha256(payload).hexdigest()

    entry = build_stepdiff_evidence_entry(
        report,
        declared_scope="step_assembly_semantic_geometric_diff",
        independent_status="PASS_NO_CHANGES",
    )
    assert entry["tool_name"] == "stepdiff"
    assert entry["artifact_ref"] == "stepdiff_report.json"
    assert entry["artifact_sha256"] == expected_sha
    assert entry["declared_scope"] == "step_assembly_semantic_geometric_diff"
    assert entry["independent_status"] == "PASS_NO_CHANGES"
    assert entry["recorded_at_utc"].endswith("Z")


@pytest.mark.parametrize(
    "bad_ref",
    [
        "/etc/passwd",
        "C:\\secret\\report.json",
        "\\\\server\\share\\report.json",
        "//server/share/report.json",
        "../outside/report.json",
        "sub/../../outside.json",
        "",
    ],
)
def test_validate_rejects_unsafe_artifact_ref(tmp_path: Path, bad_ref: str) -> None:
    report = tmp_path / "r.json"
    report.write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="artifact_ref"):
        build_stepdiff_evidence_entry(
            report,
            declared_scope="step_diff",
            independent_status="PASS",
            artifact_ref=bad_ref,
        )


@pytest.mark.parametrize(
    "forbidden_key",
    [
        "overall_pass",
        "overall_green",
        "combined_green",
        "unified_status",
        "unified_verdict",
        "machine_approved",
        "safety_certified",
        "step_content",
        "raw_gcode",
    ],
)
def test_validate_rejects_forbidden_keys(forbidden_key: str) -> None:
    entry: dict[str, object] = {
        "tool_name": "stepdiff",
        "tool_version": "0.2.1",
        "declared_scope": "step_diff",
        "independent_status": "PASS",
        "artifact_ref": "report.json",
        "artifact_sha256": "a" * 64,
        "recorded_at_utc": "2026-12-30T12:00:00Z",
        forbidden_key: True,
    }
    with pytest.raises(ValueError, match="Forbidden"):
        validate_evidence_entry(entry)


def test_validate_rejects_bad_sha256() -> None:
    entry: dict[str, object] = {
        "tool_name": "stepdiff",
        "tool_version": "0.2.1",
        "declared_scope": "step_diff",
        "independent_status": "PASS",
        "artifact_ref": "report.json",
        "artifact_sha256": "NOT_A_VALID_SHA256",
        "recorded_at_utc": "2026-12-30T12:00:00Z",
    }
    with pytest.raises(ValueError, match="artifact_sha256"):
        validate_evidence_entry(entry)
